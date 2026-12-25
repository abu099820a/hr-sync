"""VAKSINA HR -> XBAZA (Railway Postgres). Kuniga bir marta ishlaydi va tugaydi.

HR'dan faqat o'qiydi (GET /employees, /users). Oylik, intizom, nomzodlar OLINMAYDI.
Yozadi:
  ombor.hr_xodimlar        - har kungi to'liq ro'yxat
  ombor.hr_mudir_ozgarish  - zav apteka o'zgarishlari (oldingi yuklashga nisbatan)

O'zgaruvchilar (Railway -> Variables):
  HR_TOKEN      HR API token (employees.read, users.read)
  DATABASE_URL  XBAZA ulanish manzili
"""
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import psycopg

HR_URL = os.environ.get("HR_URL", "https://vaksinahr.uz/api/open/v1").rstrip("/")
MANBA = "HR"
SAQLASH_KUN = 90          # shundan eski kunlik nusxalar o'chiriladi
LIMIT = 200
TOSHKENT = timezone(timedelta(hours=5))

DDL = """
CREATE TABLE IF NOT EXISTS ombor.hr_xodimlar (
  sana date NOT NULL, hr_id bigint NOT NULL, fio text, lavozim text, rol text, holat text,
  aptek text, lat numeric, lon numeric, hr_filial_no integer, bolim_id integer, user_id bigint,
  telefon text, ishga_kirgan date, manba text NOT NULL,
  yuklangan_vaqt timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (sana, hr_id));
CREATE TABLE IF NOT EXISTS ombor.hr_mudir_ozgarish (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, sana date NOT NULL, oldingi_sana date,
  aptek text NOT NULL, turi text NOT NULL, eski_fio text, eski_telefon text,
  yangi_fio text, yangi_telefon text, lat numeric, lon numeric, manba text NOT NULL,
  yuklangan_vaqt timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS hr_mudir_ozgarish_ix1 ON ombor.hr_mudir_ozgarish (sana);
"""


def log(*a):
    print(datetime.now(TOSHKENT).strftime("%d.%m.%Y %H:%M:%S"), *a, flush=True)


def hr_get(yol, token, **q):
    url = f"{HR_URL}{yol}?{urllib.parse.urlencode(q)}"
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/json",
        "User-Agent": "vaksinmed-hr-sync/1.0"})
    for urinish in range(1, 6):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise RuntimeError("HR 401: token noto'g'ri yoki bekor qilingan (HR_TOKEN)") from None
            if e.code == 403:
                raise RuntimeError(f"HR 403: tokenda {yol} uchun ruxsat yo'q") from None
            if e.code != 429 and e.code < 500:
                raise RuntimeError(f"HR {e.code}: {yol}") from None
            sabab = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as e:
            sabab = type(e).__name__
        if urinish < 5:
            log(f"{yol}: {sabab}, {urinish}-urinish, kutilmoqda")
            time.sleep(float(os.environ.get("KUTISH", "15")) * urinish)
    raise RuntimeError(f"HR javob bermadi: {yol} ({sabab})")


def hammasi(yol, token):
    """Hamma sahifalar. Ro'yxat to'liq kelmasa xato beradi (yarim ma'lumot yozilmaydi)."""
    qatorlar, offset = {}, 0
    while True:
        j = hr_get(yol, token, limit=LIMIT, offset=offset)
        data = j.get("data")
        if not isinstance(data, list):
            raise RuntimeError(f"HR javobi kutilgandek emas: {yol}")
        for x in data:
            qatorlar[x["id"]] = x
        offset += len(data)
        if len(data) < LIMIT:
            break
        time.sleep(0.7)
    jami = j.get("total")
    if isinstance(jami, int) and len(qatorlar) < jami:
        raise RuntimeError(f"{yol}: {jami} tadan {len(qatorlar)} tasi keldi")
    return list(qatorlar.values())


def telefon(t):
    r = re.sub(r"\D", "", t or "")
    if len(r) == 9:
        r = "998" + r
    # 555555555 kabi soxta raqamlar hisobga olinmaydi
    if len(r) != 12 or len(set(r[3:])) == 1:
        return None
    return "+" + r


def joy(loc):
    """'Samarqand Marxabo |gps:39.65,66.92' -> (nom, lat, lon)"""
    if not loc:
        return None, None, None
    nom, _, gps = loc.partition("|gps:")
    m = re.match(r"\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)", gps)
    return " ".join(nom.split()) or None, *(map(float, m.groups()) if m else (None, None))


def tayyorla(employees, users):
    tel = {u["id"]: telefon(u.get("phone")) for u in users}
    out = []
    for e in employees:
        nom, lat, lon = joy(e.get("location"))
        out.append(dict(
            hr_id=e["id"], fio=" ".join((e.get("fullName") or "").split()) or None,
            lavozim=e.get("position"), rol=e.get("orgRole"), holat=e.get("employmentStatus"),
            aptek=nom, lat=lat, lon=lon, hr_filial_no=e.get("branchNo"),
            bolim_id=e.get("departmentId"), user_id=e.get("userId"),
            telefon=tel.get(e.get("userId")), ishga_kirgan=(e.get("hiredAt") or "")[:10] or None))
    return out


def yaqin(a, b, metr=60):
    if None in (a["lat"], a["lon"], b["lat"], b["lon"]):
        return False
    la1, lo1, la2, lo2 = (float(x) for x in (a["lat"], a["lon"], b["lat"], b["lon"]))
    dx = (lo1 - lo2) * 111320 * math.cos(math.radians(la1))
    return math.hypot(dx, (la1 - la2) * 111320) <= metr


def aptekalar(xodimlar):
    """aptek nomi -> {ishlayotgan mudir yoki None, koordinata, yopiq}"""
    d = {}
    for x in xodimlar:
        if x["rol"] != "manager" or not x["aptek"]:
            continue
        k = x["aptek"].casefold()
        a = d.setdefault(k, dict(aptek=x["aptek"], lat=x["lat"], lon=x["lon"], m=None, yopiq=False))
        if x["holat"] in ("working", "on_leave"):
            if a["m"] is None or x["holat"] == "working":
                a["m"] = x
        elif x["holat"] == "closed":
            a["yopiq"] = True
    return d


def odam(m):
    return m["user_id"] or (m["fio"] or "").casefold()


def solishtir(eski, yangi):
    E, Y = aptekalar(eski), aptekalar(yangi)
    juft = {k: k for k in Y if k in E}
    # nomi o'zgargan, lekin joyi o'sha aptekalar
    boshE = [k for k in E if k not in Y]
    for k in Y:
        if k not in juft:
            n = next((e for e in boshE if yaqin(Y[k], E[e])), None)
            if n:
                juft[k] = n
                boshE.remove(n)
    res = []

    def qosh(turi, a, e, y):
        res.append(dict(turi=turi, aptek=a["aptek"], lat=a["lat"], lon=a["lon"],
                        eski_fio=e and e["fio"], eski_telefon=e and e["telefon"],
                        yangi_fio=y and y["fio"], yangi_telefon=y and y["telefon"]))
    for k, a in Y.items():
        e, y = (E[juft[k]]["m"] if k in juft else None), a["m"]
        if k not in juft:
            if not a["yopiq"]:
                qosh("yangi_aptek", a, None, y)
        elif e and y:
            if odam(e) != odam(y):
                qosh("mudir_almashdi", a, e, y)
            elif e["telefon"] != y["telefon"]:
                qosh("telefon_ozgardi", a, e, y)
        elif e and not y:
            qosh("aptek_yopildi" if a["yopiq"] else "mudirsiz_qoldi", a, e, None)
        elif y:
            qosh("mudir_tayinlandi", a, None, y)
    for k in boshE:
        if E[k]["m"]:
            qosh("mudirsiz_qoldi", E[k], E[k]["m"], None)
    return res


USTUN = ["hr_id", "fio", "lavozim", "rol", "holat", "aptek", "lat", "lon", "hr_filial_no",
         "bolim_id", "user_id", "telefon", "ishga_kirgan"]


def yoz(conn, sana, xodimlar):
    with conn.transaction(), conn.cursor() as c:
        c.execute("SELECT pg_advisory_xact_lock(hashtext('hr_sync'))")
        c.execute("CREATE SCHEMA IF NOT EXISTS ombor")
        c.execute(DDL)
        c.execute("SELECT max(sana) FROM ombor.hr_xodimlar WHERE sana < %s", (sana,))
        oldin = c.fetchone()[0]
        eski = []
        if oldin:
            c.execute(f"SELECT {','.join(USTUN)} FROM ombor.hr_xodimlar WHERE sana=%s", (oldin,))
            eski = [dict(zip(USTUN, r)) for r in c.fetchall()]
            if len(xodimlar) < 0.7 * len(eski):
                raise RuntimeError(f"HR ro'yxati shubhali: kecha {len(eski)}, bugun {len(xodimlar)}. Yozilmadi")
        c.execute("DELETE FROM ombor.hr_xodimlar WHERE sana=%s OR sana < %s",
                  (sana, sana - timedelta(days=SAQLASH_KUN)))
        c.executemany(
            f"INSERT INTO ombor.hr_xodimlar (sana,manba,{','.join(USTUN)}) "
            f"VALUES (%s,%s,{','.join(['%s'] * len(USTUN))})",
            [(sana, MANBA, *(x[u] for u in USTUN)) for x in xodimlar])
        ozg = solishtir(eski, xodimlar) if oldin else []
        c.execute("DELETE FROM ombor.hr_mudir_ozgarish WHERE sana=%s", (sana,))
        for o in ozg:
            c.execute("INSERT INTO ombor.hr_mudir_ozgarish (sana,oldingi_sana,manba,"
                      f"{','.join(o)}) VALUES (%s,%s,%s,{','.join(['%s'] * len(o))})",
                      (sana, oldin, MANBA, *o.values()))
    return oldin, ozg


def qoshimcha(conn, nima, sql, args=()):
    """Asosiy yozuvga ta'sir qilmaydigan qo'shimcha amal."""
    try:
        with conn.transaction():
            conn.execute(sql, args)
    except psycopg.Error as e:
        log(f"Eslatma: {nima} bajarilmadi ({type(e).__name__})")


def main():
    yoq = [v for v in ("HR_TOKEN", "DATABASE_URL") if not os.environ.get(v, "").strip()]
    if yoq:
        raise RuntimeError("Variables'da yo'q: " + ", ".join(yoq))
    token = os.environ["HR_TOKEN"].strip()
    sana = datetime.now(TOSHKENT).date()
    xodimlar = tayyorla(hammasi("/employees", token), hammasi("/users", token))
    mudir = sum(1 for a in aptekalar(xodimlar).values() if a["m"])
    log(f"HR: {len(xodimlar)} xodim, {mudir} aptekada mudir bor")
    if not mudir:
        raise RuntimeError("HR'dan birorta ham mudir kelmadi. Yozilmadi")
    with psycopg.connect(os.environ["DATABASE_URL"].strip(), connect_timeout=30, autocommit=True) as conn:
        oldin, ozg = yoz(conn, sana, xodimlar)
        for t, n in (("hr_xodimlar", len(xodimlar)), ("hr_mudir_ozgarish", len(ozg))):
            # Claude ulagichi (oquvchi roli) o'qiy olishi uchun
            qoshimcha(conn, f"{t}: oquvchi roliga ruxsat", f"GRANT SELECT ON ombor.{t} TO oquvchi")
            qoshimcha(conn, f"{t}: yuklangan_kunlar",
                      "INSERT INTO ombor.yuklangan_kunlar (jadval,manba,sana,qatorlar,vaqt) VALUES (%s,%s,%s,%s,now()) "
                      "ON CONFLICT (jadval,manba,sana) DO UPDATE SET qatorlar=excluded.qatorlar, vaqt=now()",
                      (t, MANBA, sana, n))
    if oldin:
        log(f"XBAZA'ga yozildi: {sana}. {oldin} ga nisbatan {len(ozg)} ta o'zgarish")
    else:
        log(f"XBAZA'ga birinchi marta yozildi: {sana}. Solishtirish ertadan boshlanadi")
    for o in ozg:
        log(f"  {o['turi']}: {o['aptek']}: {o['eski_fio'] or '-'} -> {o['yangi_fio'] or '-'}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001  - token/parol logga chiqmasligi uchun qisqa xabar
        matn = str(e) if isinstance(e, RuntimeError) else type(e).__name__
        if isinstance(e, psycopg.OperationalError):
            matn = "XBAZA'ga ulanib bo'lmadi (DATABASE_URL ni tekshiring)"
        log("XATO:", matn)
        sys.exit(1)
