SIGNAL X — комплект регистрации и ручной активации доступа

Структура для GitHub:
- app.py                  -> корень репозитория (заменить существующий)
- static/index.html       -> папка static (заменить существующий)
- static/admin.html       -> папка static (добавить новый)

Render Environment:
- SECRET_KEY
- ADMIN_PASSWORD
- SUPABASE_URL
- SUPABASE_ANON_KEY
- SUPABASE_SERVICE_ROLE_KEY

Админ-панель:
https://ВАШ-ДОМЕН/admin
или
https://ВАШ-ДОМЕН/admin.html
Логин: admin
Пароль: значение ADMIN_PASSWORD в Render.

Важно: в Supabase должны быть созданы таблица public.profiles и функция
public.consume_free_prediction(uuid). SQL для функции включён отдельно в архив.
Не публикуйте SUPABASE_SERVICE_ROLE_KEY в GitHub или в браузерном коде.
