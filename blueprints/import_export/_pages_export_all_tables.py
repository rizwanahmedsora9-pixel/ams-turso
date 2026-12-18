"""Export All Tables — list → select (or select all) → one ZIP of CSVs.

Workflow (owner request, 2026-12-18):

1. Import/Export Center card → ``GET /import_export/export_all_tables``
   shows EVERY table across both databases (main + tracking) with its
   column count and live row count, one checkbox per table.
2. The operator ticks the tables they want — or one **Select all** box.
3. ``POST`` builds ONE ``.zip`` package in memory: one ``<table>.csv``
   per selected table (UTF-8-BOM so Excel opens Urdu text correctly),
   tracking tables under ``tracking/``, plus a ``_manifest.csv`` — and
   streams it back as a download.

Read-only by construction: only ``SELECT``/``COUNT(*)`` ever run here.
No pandas/Excel stack is required (pure stdlib ``csv`` + ``zipfile``),
so the feature works even when the optional data extras are missing.

Security: a submitted table name is ONLY ever used after it matches a
table declared in SQLAlchemy metadata for its bind — user input never
reaches SQL as an identifier otherwise.
"""
from ._common import *  # noqa


def _exportable_tables():
    """[(bind_key, db_label, Table)] — main bind first, then tracking.

    ``db.metadatas`` holds one MetaData per bind key, so this sees the
    main database AND the tracking store (Tasker / Promises / Follow Up).
    Within each bind the tables are sorted by name for a predictable list.
    """
    out = []
    for bind_key in sorted(db.metadatas.keys(), key=lambda k: (k is not None, k or '')):
        metadata = db.metadatas[bind_key]
        label = bind_key or 'main'
        for table in sorted(metadata.tables.values(), key=lambda t: t.name):
            out.append((bind_key, label, table))
    return out


def _quote_ident(name):
    """Double-quote an identifier — safe because names come from metadata."""
    return '"' + str(name).replace('"', '""') + '"'


def _table_engine(bind_key):
    return db.engines.get(bind_key)


def _count_rows(bind_key, table_name):
    """Live COUNT(*) for the list page; None when the table cannot be read."""
    try:
        engine = _table_engine(bind_key)
        if engine is None:
            return None
        with engine.connect() as conn:
            return int(conn.exec_driver_sql(
                f'SELECT COUNT(*) FROM {_quote_ident(table_name)}'
            ).scalar() or 0)
    except Exception:
        return None


def _csv_cell(value):
    """One CSV cell: stable, Excel-friendly rendering of any DB value."""
    if value is None:
        return ''
    if isinstance(value, bool):
        return '1' if value else '0'
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        try:
            return raw.decode('utf-8')
        except Exception:
            return raw.hex()
    if isinstance(value, datetime):
        return value.isoformat(sep=' ')
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _table_csv_bytes(bind_key, table_name):
    """SELECT * one table → (utf-8-sig CSV bytes, row count)."""
    engine = _table_engine(bind_key)
    if engine is None:
        raise RuntimeError('Database engine is unavailable.')
    buf = io.StringIO(newline='')
    writer = csv.writer(buf)
    count = 0
    with engine.connect() as conn:
        result = conn.exec_driver_sql(f'SELECT * FROM {_quote_ident(table_name)}')
        writer.writerow(list(result.keys()))
        for row in result:
            writer.writerow([_csv_cell(v) for v in row])
            count += 1
    # utf-8-sig (BOM): Excel/Sheets detect UTF-8 and render Urdu correctly.
    return buf.getvalue().encode('utf-8-sig'), count


@import_export_bp.route('/export_all_tables', methods=['GET'])
@login_required
def export_all_tables():
    """Step 1–2: list every table with counts, tick the ones to export."""
    rows = []
    for bind_key, label, table in _exportable_tables():
        rows.append({
            'name': table.name,
            'db': label,
            'columns': len(table.columns),
            'rows': _count_rows(bind_key, table.name),
        })
    total_rows = sum(r['rows'] or 0 for r in rows)
    return render_template(
        'export_all_tables.html',
        tables=rows,
        total_tables=len(rows),
        total_rows=total_rows,
    )


@import_export_bp.route('/export_all_tables', methods=['POST'])
@login_required
def export_all_tables_zip():
    """Step 3: selected tables → one in-memory ZIP of CSV files → download."""
    known = {table.name: (bind_key, label)
             for bind_key, label, table in _exportable_tables()}

    ordered, seen = [], set()
    for raw in request.form.getlist('tables'):
        name = (raw or '').strip()
        if name and name not in seen:
            seen.add(name)
            ordered.append(name)

    unknown = [n for n in ordered if n not in known]
    if unknown:
        flash('Unknown table(s) were refused: ' + ', '.join(unknown[:5]), 'danger')
        return redirect(url_for('import_export.export_all_tables'))
    if not ordered:
        flash('Select at least one table to export.', 'warning')
        return redirect(url_for('import_export.export_all_tables'))

    try:
        buf = io.BytesIO()
        manifest = []
        exported_rows = 0
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            for name in ordered:
                bind_key, label = known[name]
                data, count = _table_csv_bytes(bind_key, name)
                entry = f'{label}/{name}.csv' if label != 'main' else f'{name}.csv'
                zf.writestr(entry, data)
                manifest.append((label, name, count))
                exported_rows += count
            manifest_buf = io.StringIO(newline='')
            writer = csv.writer(manifest_buf)
            writer.writerow(['database', 'table', 'rows'])
            writer.writerows(manifest)
            zf.writestr('_manifest.csv', manifest_buf.getvalue())
        buf.seek(0)
    except Exception:
        flash('The CSV package could not be built — no changes were saved. '
              'Please retry, and contact support if the problem persists.', 'danger')
        return redirect(url_for('import_export.export_all_tables'))

    try:
        audit_log(current_user, 'export.csv_tables',
                  f'tables={len(ordered)} rows={exported_rows}')
    except Exception:
        pass

    filename = _download_filename('CSVTABLES', 'zip')
    return send_file(
        buf,
        as_attachment=True,
        download_name=filename,
        mimetype='application/zip',
    )
