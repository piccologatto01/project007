# Проверка ссылок на сайте

Программа ищет неработающие внутренние ссылки и измеряет время ответа страниц.

## Запуск

Понадобится Python 3.11 или новее. Открой терминал в папке с `pages.py`
и выполни команды для своей системы.

**Windows**

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe pages.py
```

**macOS и Linux**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python pages.py
```

В следующий раз выполни только последнюю команду.

## Первая проверка

Выбери пункт **1** и трижды нажми Enter. Программа проверит до 10 страниц
на сайте `https://education.yandex.ru` с глубиной обхода до 3 переходов.
Можно ввести свой адрес, лимит страниц и глубину.

Отчёты сохраняются в папке `data/checks` в формате CSV.
Чтобы открыть отчёт, выбери пункт **2**, укажи тот же адрес и лимит,
затем выбери номер проверки. Enter откроет последнюю.

В меню также можно сравнить две проверки, посмотреть статистику времени
ответа и найти пять самых медленных страниц.

## Команда

- [@piccologatto01](https://github.com/piccologatto01)
- [Екатерина (@mikayra)](https://github.com/mikayra)
