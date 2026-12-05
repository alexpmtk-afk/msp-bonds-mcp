"""Read-only VTB grid PDF adapter for the depository reconciliation core.

Only the observed, ruled, text-layer statement layout is supported. No OCR,
account mapping, investment decisions, or write authorization.
"""
from hashlib import sha256
from io import BytesIO
import re

from .depot_xlsx import HEADERS, ReviewRequired, norm, parse_rows, require

MAX_BYTES = 32 * 1024 * 1024
MAX_PAGES = 300
MAX_CHARS = 2_000_000
MAX_EDGES = 100_000
MAX_ROWS = 100_000
COLS = 'ABCDEFGHI'
HEADER = tuple(HEADERS)
TOTALS = ('Итого по разделу (шт.):', 'Итого по счету (шт.):')
TITLE = 'ВЫПИСКА О СОСТОЯНИИ СЧЕТА ДЕПО'
PREAMBLE_PREFIXES = ('ОГРН ', 'Адрес местонахождения:', 'Почтовый адрес:',
                     'Телефон:', 'ФИО/Наименование Депонента:',
                     'Удостоверяющий документ:', 'Тип счета депо:',
                     'Наименование счета депо:')
TRAILING_PREFIXES = ('Исполнитель:', 'Дата последнего движения по счету депо:',
                     'Дата формирования отчета:', 'Ответственный сотрудник:')


def _table_row(values, cells):
    require(len(values) == len(cells) == 9, 'PDF_COLUMN_COUNT')
    fields = [norm(v or '') for v in values]
    # The PDF template wraps this specific word across a line inside a cell.
    if fields[6] == 'Номинальна я стоимость одной ЦБ (3)':
        fields[6] = 'Номинальная стоимость одной ЦБ (3)'
    if fields[0] in TOTALS:
        require(not any(fields[1:-1]) and fields[-1], 'PDF_INVALID_SUBTOTAL')
    else:
        require(all(c is not None for c in cells), 'PDF_MISSING_CELL_BOUNDARY')
        require(all(fields[i] for i in (0,1,2,4,5,8)), 'PDF_MISSING_REQUIRED_CELL')
    if fields[0] == HEADER[0]:
        require(tuple(fields) == HEADER, 'PDF_UNKNOWN_HEADERS')
    return {col: value for col, value in zip(COLS, fields) if value}


def _metadata(line, page_no, page_count, phase):
    """Return only needed metadata; never retain owner identity or signatures."""
    if line == f'страница {page_no} из {page_count}':
        return 'footer', None
    if line == TITLE or re.fullmatch(r'за \d{2}\.\d{2}\.\d{4}г?\.? \(на конец операционного дня\)', line) or line.startswith('Номер счета депо:'):
        require(page_no == 1 and phase == 'preamble', 'PDF_UNEXPECTED_PREAMBLE')
        return 'row', {'A': line}
    for label in ('Раздел счета депо:', 'Место хранения:'):
        if line.startswith(label):
            value = norm(line[len(label):]); require(value, 'PDF_MISSING_SCOPE')
            require(phase in ('preamble', 'between'), 'PDF_SCOPE_INSIDE_BLOCK')
            return 'row', {'A': label, 'B': value}
    if line == 'Итого на счете депо:':
        require(phase == 'between', 'PDF_UNEXPECTED_ACCOUNT_TOTAL')
        return 'row', {'A': line}
    if page_no == 1 and phase == 'preamble' and (line == 'Банк ВТБ (ПАО)' or line.startswith(PREAMBLE_PREFIXES)):
        return 'ignore', None
    if phase == 'closed' and (line.startswith(TRAILING_PREFIXES) or line == 'М.П.' or line in ('(2) Для номерных ценных бумаг', '(3) Первоначальная номинальная стоимость ценной бумаги (при наличии)')):
        return 'ignore', None
    raise ReviewRequired('PDF_UNKNOWN_OUTSIDE_TEXT')


def _extract_rows(pdf):
    require(not pdf.doc.encryption, 'PDF_ENCRYPTED')
    page_count = len(pdf.pages)
    require(0 < page_count <= MAX_PAGES, 'PDF_PAGE_LIMIT')
    rows, coords = [], {}
    chars = edges = 0
    phase = 'preamble'
    def append(row, location=None):
        idx = len(rows)+1
        require(idx <= MAX_ROWS, 'PDF_ROW_LIMIT')
        rows.append((idx,row))
        if location is not None: coords[idx] = location
    for n,page in enumerate(pdf.pages,1):
        require(page.rotation == 0 and page.width > page.height, 'PDF_UNSUPPORTED_PAGE_LAYOUT')
        chars += len(page.chars); edges += len(page.edges)
        require(chars <= MAX_CHARS and edges <= MAX_EDGES, 'PDF_COMPLEXITY_LIMIT')
        tables = sorted(page.find_tables(), key=lambda t: (t.bbox[1],t.bbox[0]))
        cursor = 0; footer_count = 0; usable_grid = False
        def gap(start,end):
            nonlocal footer_count
            if end <= start: return
            text = page.crop((0,start,page.width,end)).extract_text() or ''
            for raw in text.splitlines():
                line = norm(raw)
                if not line: continue
                require(not footer_count, 'PDF_TEXT_AFTER_FOOTER')
                kind,row = _metadata(line,n,page_count,phase)
                if kind == 'footer': footer_count += 1
                elif kind == 'row': append(row)
        for ti,table in enumerate(tables,1):
            x0,y0,x1,y1 = table.bbox
            require(x0>=0 and x1<=page.width and y1<=page.height and y1>0, 'PDF_GRID_OUTSIDE_PAGE')
            extracted = table.extract()
            require(len(extracted)==len(table.rows), 'PDF_ROW_GEOMETRY_MISMATCH')
            # Known blank continuation border at the upper page boundary only.
            if y0<0:
                require(cursor==0 and len(extracted)==1 and len(extracted[0])==9 and not any(norm(v or '') for v in extracted[0]), 'PDF_UNSUPPORTED_CLIPPED_GRID')
                cursor=y1
                continue
            require(y0>=cursor and not footer_count, 'PDF_OVERLAPPING_TABLES')
            # Text beside the grid must not disappear when vertical gaps are read.
            for char in page.chars:
                cy = (char['top'] + char['bottom']) / 2
                cx = (char['x0'] + char['x1']) / 2
                require(not (y0 <= cy < y1 and not x0 <= cx <= x1 and norm(char.get('text',''))),
                        'PDF_TEXT_BESIDE_GRID')
            gap(cursor,y0)
            usable_grid = True
            for ri,(values,geom) in enumerate(zip(extracted,table.rows),1):
                row=_table_row(values,geom.cells)
                if row.get('A')==HEADER[0]:
                    require(phase in ('preamble','between'), 'PDF_UNEXPECTED_HEADER')
                    phase='block'
                else:
                    require(phase=='block', 'PDF_DATA_OUTSIDE_BLOCK')
                append(row, {'source_page':n,'source_table':ti,'source_table_row':ri,
                             'source_bbox_pt':tuple(round(v,3) for v in geom.bbox)})
                if row.get('A') == TOTALS[0]: phase='between'
                elif row.get('A') == TOTALS[1]: phase='closed'
            cursor=y1
        gap(cursor,page.height)
        require(footer_count==1, 'PDF_MISSING_OR_DUPLICATE_FOOTER')
        require(usable_grid or phase=='closed', 'PDF_MISSING_PAGE_GRID')
    require(phase=='closed', 'PDF_INCOMPLETE_REPORT')
    return rows,coords


def parse_depot_pdf(data):
    """Read one supported PDF; never return partial records on error."""
    try:
        require(isinstance(data,bytes) and len(data)<=MAX_BYTES and b'%PDF-' in data[:1024], 'PDF_INPUT_LIMIT_OR_SIGNATURE')
        try:
            import pdfplumber
        except ImportError:
            raise ReviewRequired('PDF_GRID_EXTRACTOR_UNAVAILABLE')
        with pdfplumber.open(BytesIO(data)) as pdf:
            rows, coords = _extract_rows(pdf)
            page_count = len(pdf.pages)
        result = parse_rows('PDF',rows,sha256(data).hexdigest())
        for position in result['positions']:
            position.update(coords[position.pop('source_row')]);position.pop('source_sheet')
        result.update(source_format='PDF',page_count=page_count)
        return result
    except ReviewRequired as exc:
        return {'status':'NEEDS_REVIEW','reason':str(exc),'positions':[],'write_authorized':False}
    except Exception:
        return {'status':'NEEDS_REVIEW','reason':'PDF_READ_FAILURE','positions':[],'write_authorized':False}
