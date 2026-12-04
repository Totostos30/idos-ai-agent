# Рабочая папка агента

`agent-workspace/` — свободная папка Эйдоса для собственных файлов агента. Она целиком
исключена из git (`.gitignore`) и не является частью программы IDOS.

## Структура

```text
agent-workspace/
├─ libs/          сторонние библиотеки, wheels, архивы
├─ scripts/       переиспользуемые скрипты
├─ projects/      файлы конкретных задач
├─ notes/         заметки и выдержки
├─ cache/         временное, можно удалять
└─ graphify-out/  graph.json, GRAPH_REPORT.md, graph.html
```

## Graphify

После добавления скриптов инструмент `graph` строит граф рабочей папки:

```text
graph action=update
graph action=query query="как устроен сборщик отчётов"
graph action=node name="build_report()"
graph action=path from="build_report()" to="load_data()"
graph action=affected name="load_data()"
```

Граф лежит в `agent-workspace/graphify-out/graph.json`. Если его ещё нет,
`query` попросит сначала выполнить `update`. Сам IDOS использует отдельный
граф в корневом `graphify-out/`.

## Документы

Инструмент `document` читает и редактирует современные Office/OpenDocument
файлы и PDF:

```text
document action=read path="agent-workspace/projects/report.docx"
document action=replace path=".../report.docx" old="Старый" new="Новый"
document action=set_cell path=".../data.xlsx" sheet="Лист1" cell="B2" value="42"
document action=add_slide path=".../slides.pptx" title="Итоги" text="..."
document action=convert path=".../report.pdf" to="docx"
document action=convert path=".../report.docx" to="pdf"
```

Legacy `.doc/.xls/.ppt` не поддерживаются. PDF редактируется через
конвертацию в DOCX; вёрстка при обратной конвертации сохраняется частично
(текст, абзацы и таблицы), оригинал всегда остаётся в `Temp/backups`.
