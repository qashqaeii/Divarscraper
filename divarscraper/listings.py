"""Listing metadata, URL validation and spreadsheet export.

Visible page text stays redacted. A contact phone is stored only when the
contact step explicitly supplies one.
"""
from dataclasses import dataclass, replace
from pathlib import Path
import re
from urllib.parse import quote, unquote, urlencode, urljoin, urlsplit

ORIGIN = "https://divar.ir"
MAX_LISTINGS = 50
DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
PHONE = re.compile(r"(?<!\d)(?:(?:\+?98|0098)[\s().-]*|0[\s().-]*)?9(?:[\s().-]*\d){9}(?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}")
TOKEN = re.compile(r"[A-Za-z0-9_-]{6,32}\Z")
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")


def clean_text(value: str, limit: int = 200) -> str:
    text = " ".join(str(value or "").split()).translate(DIGITS)
    text = EMAIL.sub("[حذف‌شده]", PHONE.sub("[حذف‌شده]", text))
    return text[:limit]


def is_divar_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == "https" and parsed.hostname == "divar.ir"
                and parsed.username is None and parsed.password is None
                and parsed.port in (None, 443))
    except ValueError:
        return False


def canonical_listing_url(href: str) -> str | None:
    if not isinstance(href, str) or not href:
        return None
    url = urljoin(ORIGIN, href)
    if not is_divar_url(url):
        return None
    parts = urlsplit(url).path.strip("/").split("/")
    if len(parts) not in (2, 3) or parts[0] != "v":
        return None
    token = unquote(parts[-1])
    if not TOKEN.fullmatch(token):
        return None
    return f"{ORIGIN}/v/{token}"


def unique_listings(hrefs, known=()):
    seen = set(known)
    for href in hrefs:
        canonical = canonical_listing_url(href)
        if canonical and canonical not in seen:
            seen.add(canonical)
            yield canonical


def search_url(city: str, query: str) -> str:
    city = city.strip().lower()
    query = query.strip()
    if not SLUG.fullmatch(city):
        raise ValueError("شناسه شهر نامعتبر است؛ مانند tehran یا shiraz.")
    if not query or len(query) > 200:
        raise ValueError("عبارت جست‌وجو باید بین ۱ تا ۲۰۰ کاراکتر باشد.")
    return f"{ORIGIN}/s/{quote(city)}?{urlencode({'q': query})}"


def validate_results_url(value: str) -> tuple[str, str]:
    """Return the public results URL unchanged and its city slug."""
    url = value.strip()
    if (not url or any(ord(char) < 32 or ord(char) == 127 for char in url)
            or "\\" in url or not is_divar_url(url)):
        raise ValueError("لینک معتبر HTTPS دیوار را وارد کنید.")
    parts = urlsplit(url).path.removesuffix("/").split("/")
    if len(parts) < 3 or parts[:2] != ["", "s"] or not all(SLUG.fullmatch(part) for part in parts[2:]):
        raise ValueError("لینک صفحه نتایج جست‌وجوی دیوار را وارد کنید؛ نه لینک یک آگهی.")
    return url, parts[2]


# Explicit public, non-contact labels only. Unknown rows are ignored.
PRICE_LABELS = ("قیمت کل", "قیمت", "قیمت هر متر", "ودیعه", "اجارهٔ ماهانه", "اجاره ماهانه", "اجاره")
FEATURE_LABELS = ("متراژ", "ساخت", "سال ساخت", "اتاق", "تعداد اتاق", "طبقه", "آسانسور", "پارکینگ", "انباری", "کارکرد", "مدل", "وضعیت کالا")
CONTACT_STATUS = {
    "ok": "دریافت شد",
    "chat_only": "فقط چت",
    "unavailable": "شماره ندارد",
    "captcha": "کپچا",
    "provider_blocked": "محدودیت دیوار",
    "auth_expired": "نشست منقضی",
    "exhausted": "سشن سالم نماند",
}


@dataclass(frozen=True)
class Listing:
    token: str
    url: str
    title: str
    city: str
    price: str = ""
    features: str = ""
    phone: str = ""
    contact_status: str = ""
    via_session: str = ""

    def with_contact(self, phone="", status="", via=""):
        return replace(self, phone=phone or "", contact_status=status or "", via_session=via or "")

    @classmethod
    def from_visible(cls, url: str, title: str, city: str, fields: list[tuple[str, str]]):
        canonical = canonical_listing_url(url)
        title = clean_text(title)
        if not canonical or not title:
            raise ValueError("آگهی فاقد عنوان یا لینک معتبر است.")
        values = {clean_text(k).strip(":："): clean_text(v, 100) for k, v in fields}
        def show(labels):
            return " | ".join(f"{label}: {values[label]}" for label in labels if values.get(label))
        return cls(canonical.rsplit("/", 1)[-1], canonical, title, clean_text(city, 80), show(PRICE_LABELS), show(FEATURE_LABELS))


def excel_text(value: str) -> str:
    # Avoid formula execution from user-generated listing titles.
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def export_xlsx(listings: list[Listing], path: str | Path):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    wb = Workbook()
    ws = wb.active
    ws.title = "آگهی‌ها"
    ws.sheet_view.rightToLeft = True
    ws.append(["شناسه", "عنوان", "شهر جست‌وجو", "قیمت", "ویژگی‌ها", "لینک آگهی", "شماره تماس", "وضعیت تماس", "نشست"])
    for cell in ws[1]:
        cell.fill = PatternFill("solid", fgColor="172337")
        cell.font = Font(color="FFFFFF", bold=True)
    for item in listings:
        ws.append([excel_text(v) for v in (item.token, item.title, item.city, item.price, item.features)]
                   + ["مشاهده آگهی", excel_text(item.phone), excel_text(CONTACT_STATUS.get(item.contact_status, "")), excel_text(item.via_session)])
        cell = ws.cell(ws.max_row, 6)
        canonical = canonical_listing_url(item.url)
        if canonical:
            cell.hyperlink = canonical
            cell.style = "Hyperlink"
        ws.cell(ws.max_row, 7).number_format = "@"
    for column, width in zip("ABCDEFGHI", (18, 48, 20, 42, 55, 22, 16, 18, 16)):
        ws.column_dimensions[column].width = width
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    wb.save(path)
