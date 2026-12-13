"""Формирование, предпросмотр, печать и экспорт заказа в PDF."""
from __future__ import annotations
import html
from datetime import datetime
from pathlib import Path
from PySide6.QtCore import QMarginsF
from PySide6.QtGui import QTextDocument, QPageLayout, QPageSize
from PySide6.QtPrintSupport import QPrinter, QPrintPreviewDialog, QPrintDialog
from PySide6.QtWidgets import QFileDialog
from ..services.settings_service import SettingsService

ONES = ("ноль","один","два","три","четыре","пять","шесть","семь","восемь","девять")
TEENS = ("десять","одиннадцать","двенадцать","тринадцать","четырнадцать","пятнадцать","шестнадцать","семнадцать","восемнадцать","девятнадцать")
TENS = ("","","двадцать","тридцать","сорок","пятьдесят","шестьдесят","семьдесят","восемьдесят","девяносто")
HUNDREDS = ("","сто","двести","триста","четыреста","пятьсот","шестьсот","семьсот","восемьсот","девятьсот")

def _triad_words(number: int, feminine: bool = False) -> str:
    words=[]
    h=number//100; t=(number//10)%10; u=number%10
    if number == 0: return "ноль"
    if h: words.append(HUNDREDS[h])
    if t==1: words.append(TEENS[u])
    else:
        if t: words.append(TENS[t])
        if u: words.append(("ноль","одна","две","три","четыре","пять","шесть","семь","восемь","девять")[u] if feminine else ONES[u])
    return " ".join(words)

def _plural(n: int, forms: tuple[str,str,str]) -> str:
    n=abs(n)%100
    if 11<=n<=14: return forms[2]
    n%=10
    return forms[0] if n==1 else forms[1] if 2<=n<=4 else forms[2]

def amount_in_words(kopecks: int) -> str:
    """Преобразует сумму в копейках в русскую запись."""
    if kopecks < 0: raise ValueError("Сумма не может быть отрицательной")
    rubles, cents = divmod(int(kopecks),100)
    if rubles > 999_999_999: raise ValueError("Сумма слишком велика для печатной формы")
    groups=[]
    millions, rest=divmod(rubles,1_000_000)
    thousands, units=divmod(rest,1000)
    if millions: groups.append(_triad_words(millions)+" "+_plural(millions,("миллион","миллиона","миллионов")))
    if thousands: groups.append(_triad_words(thousands,True)+" "+_plural(thousands,("тысяча","тысячи","тысяч")))
    if units or not groups: groups.append(_triad_words(units))
    return " ".join(groups)+ " "+_plural(rubles,("рубль","рубля","рублей"))+f" {cents:02d} "+_plural(cents,("копейка","копейки","копеек"))

def _e(value) -> str:
    return html.escape(str(value or ""))

class OrderPrintService:
    """Строит клиентскую и внутреннюю печатные формы заказа."""
    def __init__(self, conn):
        self.conn=conn
        self.settings=SettingsService(conn)

    def document(self, order_id: int, internal: bool=False) -> QTextDocument:
        order=self.conn.execute("""SELECT o.*,COALESCE(c.full_name,json_extract(o.customer_snapshot_json,'$.full_name'),'—') customer_name,
            COALESCE(c.phone,json_extract(o.customer_snapshot_json,'$.phone'),'') customer_phone,
            COALESCE(c.inn,json_extract(o.customer_snapshot_json,'$.inn'),'') customer_inn
            FROM orders o LEFT JOIN customers c ON c.id=o.customer_id WHERE o.id=?""",(order_id,)).fetchone()
        if not order: raise ValueError("Заказ не найден")
        items=self.conn.execute("SELECT * FROM order_items WHERE order_id=? ORDER BY sort_order,id",(order_id,)).fetchall()
        def money(k): return f"{int(k or 0)/100:,.2f} ₽".replace(",", " ")
        rows=[]
        for i,item in enumerate(items,1):
            discount=int(item["line_discount_kop"] or 0)+int(item["allocated_order_discount_kop"] or 0)
            extra=f"<td>{money(item['unit_cost_kop'])}</td><td>{money((int(item['line_net_kop'])-int(item['allocated_order_discount_kop'] or 0))-(int(item['unit_cost_kop'] or 0)*float(item['qty'])) )}</td>" if internal else ""
            rows.append(f"<tr><td>{i}</td><td>{_e(item['sku_snapshot'])}</td><td>{_e(item['name_snapshot'])}</td><td>{_e(item['pot_snapshot'])}</td><td>{item['qty']:g}</td><td>{money(item['unit_price_kop'])}</td><td>{money(discount)}</td><td>{money(item['line_net_kop'])}</td>{extra}</tr>")
        company=self.settings.get("company_name","") or ""
        logo=self.settings.get("logo_path","") or ""
        logo_html=f'<img src="{_e(logo)}" height="28">' if logo and Path(logo).is_file() else ""
        footer=_e(self.settings.get("print_footer_text",""))
        cols="<th>Закупка</th><th>Прибыль*</th>" if internal else ""
        status={"draft":"Черновик","confirmed":"Подтверждён","assembled":"Собран","shipped":"Отгружен","delivered":"Доставлен","completed":"Завершён","cancelled":"Отменён"}.get(order["status"],order["status"])
        html_doc=f"""<html><head><meta charset="utf-8"><style>
        @page{{margin:0}}
        body{{font-family:Arial,sans-serif;font-size:6.5pt;line-height:1.05;color:#202820;margin:0;padding:0}}
        h1{{font-size:10pt;color:#234b2b;margin:0 0 2px 0}}
        h3{{font-size:7pt;margin:3px 0 1px 0}}
        p{{margin:2px 0}}
        table{{width:100%;border-collapse:collapse;margin:2px 0}}
        td,th{{border:1px solid #9aa99a;padding:1.5px 3px;line-height:1.0}}
        th{{background:#edf3ed;font-size:6pt}}
        .muted{{color:#586658}}.total{{font-size:9pt;font-weight:bold;text-align:right;margin:2px 0}}
        .company td{{vertical-align:top}} .items td{{white-space:nowrap}}
        .items td:nth-child(3){{white-space:normal}}
        .signatures td{{padding-top:5px}}
        </style></head><body>
        <table class="company" style="border:0"><tr><td style="border:0">{logo_html}<h1>{_e(company or 'Заказ')}</h1>
        {_e(self.settings.get('company_inn',''))}<br>{_e(self.settings.get('company_address',''))}<br>
        {_e(self.settings.get('company_phone',''))} · {_e(self.settings.get('company_email',''))}</td>
        <td style="border:0;text-align:right"><h1>ЗАКАЗ № {_e(order['number'])}</h1>
        Дата: {_e(order['created_at'])}<br>Статус: {_e(status)}<br>Менеджер: {_e(order['manager'])}<br>
        Доставка: {_e(order['delivery_date']) or '—'}</td></tr></table>
        <h3>Покупатель</h3>{_e(order['customer_name'])} · Телефон: {_e(order['customer_phone'])} · ИНН: {_e(order['customer_inn'])} · Адрес: {_e(order['address_text'])}
        <h3>Позиции</h3><table class="items"><thead><tr><th>№</th><th>Артикул</th><th>Наименование</th><th>Горшок / категория</th><th>Кол-во</th><th>Цена</th><th>Скидка</th><th>Сумма</th>{cols}</tr></thead>
        <tbody>{''.join(rows)}</tbody></table>
        <p>Подытог: {money(order['subtotal_gross_kop'])}<br>Скидки по позициям: {money(order['line_discount_total_kop'])}<br>
        Скидка на заказ: {money(order['order_discount_kop'])}<br>Доставка: {money(order['delivery_cost_kop'])}</p>
        <p class="total">ИТОГО: {money(order['total_kop'])}</p>
        <p><b>Сумма прописью:</b> {_e(amount_in_words(order['total_kop']))}</p>
        <p>Комментарий: {_e(order['comment'])}</p><p>{footer}</p>
        <br><table class="signatures"><tr><td style="border:0">Отпустил: __________________</td><td style="border:0">Получил: __________________</td></tr></table>
        {'<p class="muted">* Внутренний документ: закупочная стоимость и расчётная прибыль.</p>' if internal else ''}
        </body></html>"""
        doc=QTextDocument()
        doc.setHtml(html_doc)
        doc.setPageSize(QPageSize(QPageSize.PageSizeId.A4).size(QPageSize.Unit.Point).transposed())
        return doc

    def preview(self, order_id: int, parent=None, internal: bool=False):
        printer=QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setPageOrientation(QPageLayout.Orientation.Landscape); printer.setPageMargins(QMarginsF(6, 6, 6, 6), QPageLayout.Unit.Millimeter)
        dialog=QPrintPreviewDialog(printer,parent)
        doc=self.document(order_id,internal)
        dialog.paintRequested.connect(doc.print_)
        dialog.exec()

    def print_dialog(self, order_id: int, parent=None, internal: bool=False):
        printer=QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setPageOrientation(QPageLayout.Orientation.Landscape); printer.setPageMargins(QMarginsF(6, 6, 6, 6), QPageLayout.Unit.Millimeter)
        dialog=QPrintDialog(printer,parent)
        if dialog.exec()==QPrintDialog.DialogCode.Accepted:
            self.document(order_id,internal).print_(printer)

    def save_pdf(self, order_id: int, path: str, internal: bool=False):
        printer=QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(path)
        printer.setPageOrientation(QPageLayout.Orientation.Landscape); printer.setPageMargins(QMarginsF(6, 6, 6, 6), QPageLayout.Unit.Millimeter)
        self.document(order_id,internal).print_(printer)
        return path

    def choose_and_save_pdf(self, order_id: int, parent=None, internal: bool=False):
        order=self.conn.execute("SELECT number,created_at FROM orders WHERE id=?",(order_id,)).fetchone()
        if not order: raise ValueError("Заказ не найден")
        default=f"order_{order['number']}_{datetime.now():%Y-%m-%d}.pdf"
        path,_=QFileDialog.getSaveFileName(parent,"Сохранить заказ в PDF",default,"PDF (*.pdf)")
        if path:
            if not path.lower().endswith(".pdf"): path += ".pdf"
            self.save_pdf(order_id,path,internal)
            return path
        return None

    def autosave(self, order_id: int):
        if self.settings.get("pdf_autosave_enabled","0")!="1": return None
        directory_value=(self.settings.get("pdf_autosave_dir","") or "").strip()
        if not directory_value: return None
        directory=Path(directory_value)
        directory.mkdir(parents=True,exist_ok=True)
        order=self.conn.execute("SELECT number FROM orders WHERE id=?",(order_id,)).fetchone()
        if not order: return None
        path=directory/f"order_{order['number']}_{datetime.now():%Y-%m-%d}.pdf"
        self.save_pdf(order_id,str(path))
        return str(path)
