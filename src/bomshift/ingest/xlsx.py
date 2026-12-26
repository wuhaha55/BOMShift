"""将单表、静态值的 XLSX BOM 转成内存 CSV，保留工作表行号。"""

import csv
from io import StringIO
from zipfile import BadZipFile, ZipFile

from defusedxml.ElementTree import iterparse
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


def _price_literals(path, sheet, price_header):
    """仅报价列可读取 XML 原始数值。不得从工作簿的浮点对象反推价格。"""
    columns = {c.column_letter for c in sheet[1] if price_header(str(c.value))}
    if not columns:
        return {}
    values = {}
    with ZipFile(path) as archive:
        sheets = [s for s in archive.namelist() if s.startswith("xl/worksheets/") and s.endswith(".xml")]
        if len(sheets) != 1:
            raise ValueError("报价工作表来源不唯一")
        with archive.open(sheets[0]) as source:
            for _, cell in iterparse(source):
                if not cell.tag.endswith("}c"):
                    continue
                ref = cell.get("r", "")
                if ref.rstrip("0123456789") in columns and cell.get("t", "n") == "n":
                    value = cell.findtext("{*}v")
                    if value:
                        if ref in values:
                            raise ValueError("报价单元格重复")
                        values[ref] = value
                cell.clear()
    return values


def read_sheet(path, *, price_header=None, ignore_header=None):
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
        prices = _price_literals(path, sheet, price_header) if price_header else {}
        ignored = {c.column for c in sheet[1] if ignore_header and ignore_header(str(c.value))}
        tiered = {c.column for c in sheet[1] if price_header and price_header(str(c.value))}
        stream = StringIO(newline="")
        writer = csv.writer(stream, lineterminator="\n")
        for row in sheet.iter_rows():
            fields = []
            for cell in row:
                if cell.row > 1 and cell.column in ignored:
                    fields.append("")
                elif cell.row > 1 and cell.column in tiered and cell.data_type == "s":
                    fields.append(cell.value or "")
                elif cell.coordinate in prices and cell.data_type == "n" and not cell.is_date:
                    if "%" in cell.number_format or "$" in cell.number_format:
                        raise ValueError("报价请使用人民币单价")
                    fields.append(prices[cell.coordinate])
                else:
                    fields.append(_value(cell))
            writer.writerow(fields)
        stream.seek(0)
        return stream
    finally:
        book.close()
