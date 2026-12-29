"""Offline quote responses and CSV assertions shared by the fetch suites."""
import csv
import json


def product_id_response(pid):
    return json.dumps({"result": {"lcsc": {"id": pid}}}).encode()


def product_page(record, brand="", *, price="0.01", full_html=False, **web):
    web.update(productRecord=record, brandVO={"brandName": brand})
    data = {"props": {"pageProps": {"price": price, "webData": web}}}
    if not full_html:
        return '<script id="__NEXT_DATA__">' + json.dumps(data) + "</script>"
    return ('<html><script id="__NEXT_DATA__" type="application/json">'
            + json.dumps(data, ensure_ascii=False) + "</script></html>")


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))
