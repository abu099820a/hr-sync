# HR → XBAZA (hr-sync)

Ҳар куни HR (vaksinahr.uz) дан ходимлар ва зав. аптекаларни XBAZA'га олади. HR'да ҳеч нарсани ўзгартирмайди.

| Жадвал | Нима бор |
|---|---|
| `ombor.hr_xodimlar` | Ҳар кунги рўйхат: Ф.И.Ш., лавозим, аптека, телефон, ҳолат (90 кун сақланади) |
| `ombor.hr_mudir_ozgarish` | Зав. аптека ўзгаришлари: алмашди, телефони ўзгарди, мудирсиз қолди, янги тайинланди, янги аптека |

Ойлик, интизом ва номзодлар олинмайди.

## Railway'га қўйиш

1. **Токен.** HR админидан янги токен олинг, рухсатлари фақат `employees.read` ва `users.read`. Скриншотда кўринган эскисини бекор қилдиринг.
2. **GitHub.** Янги **Private** репозиторий очинг (`hr-sync`), шу папкадаги файлларни VS Code'дан push қилинг.
3. **Railway.** XBAZA турган лойиҳада: **New → GitHub Repo → hr-sync**.
4. **Variables** бўлимида иккита ўзгарувчи қўшинг:
   - `HR_TOKEN` = янги токен
   - `DATABASE_URL` = XBAZA Postgres'нинг `DATABASE_URL` ига reference (Variable Reference орқали танланг, қўлда кўчирманг)
5. **Settings → Start Command:** `python hr_sync.py`
6. Deploy қилинг ва **Logs**'ни кўринг. Тўғри бўлса шундай ёзади:
   `XBAZA'ga birinchi marta yozildi: ... Solishtirish ertadan boshlanadi`
7. Шундан кейин **Settings → Cron Schedule:** `0 2 * * *` (UTC, яъни Тошкент вақти билан 07:00).

Токен ва паролни кодга, GitHub'га ёки чатга ёзманг, фақат Variables'га.

## Логда хато чиқса

| Ёзув | Нима қилиш керак |
|---|---|
| `HR 401` | Токен нотўғри ёки бекор қилинган: `HR_TOKEN` ни янгиланг |
| `HR 403` | Токенда `employees.read` ёки `users.read` рухсати йўқ |
| `Variables'da yo'q` | Ўзгарувчи қўшилмаган |
| `XBAZA'ga ulanib bo'lmadi` | `DATABASE_URL` ни текширинг |
| `shubhali` / `tasi keldi` | HR рўйхати тўлиқ келмаган. Эски маълумот сақланган, кейинги куни ўзи қайта уринади |
