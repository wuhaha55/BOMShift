"""将单表、静态值的 XLSX BOM 转成内存 CSV，保留工作表行号。"""

import csv
from io import StringIO
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException


def _value(cell):
    value = cell.value
    if value is None:
        return ""
    if cell.data_type in ("f", "e") or cell.is_date:
        raise ValueError(f"{cell.coordinate} 含公式、错误或日期，请提供静态 BOM 值")
    if isinstance(value, str):
        if any(c in value for c in "\r\n"):
            raise ValueError(f"{cell.coordinate} 含换行，请先整理为单行值")
        return value
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, int) and cell.number_format in ("General", "0"):
        return str(value)
    raise ValueError(f"{cell.coordinate} 请使用带单位的文本，保留小数、前导零与规格")


def read_sheet(path):
    try:
        with ZipFile(path) as archive:
            if sum(f.file_size for f in archive.infolist()) > 32 * 1024 * 1024:
                raise ValueError("BOM 工作簿解压后超过 32 MiB，请导出 CSV")
            if any(f.startswith("xl/externalLinks/") or f.endswith("vbaProject.bin")
                   for f in archive.namelist()):
                raise ValueError("请移除外部引用或宏后重新导入")
        book = load_workbook(path, data_only=False, keep_links=False)
    except (BadZipFile, InvalidFileException, KeyError, SyntaxError) as exc:
        raise ValueError("无法读取 XLSX，请提供有效的单表 BOM") from exc
    try:
        if len(book.sheetnames) != 1 or len(book.worksheets) != 1:
            raise ValueError("只接受单工作表 BOM，请先明确装配变体")
        sheet = book.worksheets[0]
        if (sheet.sheet_state != "visible" or sheet.merged_cells.ranges
                or any(d.hidden for d in sheet.row_dimensions.values())
                or any(d.hidden for d in sheet.column_dimensions.values())):
            raise ValueError("请展开隐藏内容并取消合并单元格")
        if sheet.max_row * sheet.max_column > 1_000_000:
            raise ValueError("工作表范围过大，请精简或导出 CSV")
        stream = StringIO(newline="")
        writer = csv.writer(stream, lineterminator="\n")
        for row in sheet.iter_rows():
            writer.writerow([_value(cell) for cell in row])
        stream.seek(0)
        return stream
    finally:
        book.close()
