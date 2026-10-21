"""Validation against an estimator-completed manual takeoff (scope section 4, Phase 1).

Pure library, no DB access (like ``app.takeoff``):

* :mod:`.parse` reads the estimator's spreadsheet (.xlsx / .csv), finds the header row and
  the columns, and turns each row into a :class:`~.parse.ManualLine` (category, system,
  size, item type, quantity in LF or EA) — or keeps it with the reason it is not compared.
* :mod:`.vocab` holds the estimator vocabulary used to read free-text descriptions.
* :mod:`.compare` matches those lines with the project takeoff by (category, system,
  size, item type) and computes differences, statuses, totals and acceptance checks.
* :mod:`.report` renders the Phase 1 feasibility report (Markdown / HTML) and
  :mod:`.workbook` the comparison workbook (.xlsx).

``app.services.benchmarks`` loads rows from the DB and calls these.
"""
