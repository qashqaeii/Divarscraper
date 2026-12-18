"""Visible browser, per-user profile and bounded public listing collection.

The site itself handles authentication and OTP. No cookie/token inspection,
contact endpoint, CAPTCHA solving, or automated login is implemented.
"""
from contextlib import contextmanager
import os
from pathlib import Path
from threading import Event

from .listings import MAX_LISTINGS, Listing, is_divar_url, search_url, unique_listings, canonical_listing_url
from .chrome_runtime import chrome_path


class StopRequested(Exception):
    pass


class ProviderRestriction(Exception):
    pass


class UnrecognizedPage(Exception):
    pass


def profile_dir() -> Path:
    root = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_DATA_HOME")
    base = Path(root) if root else Path.home() / ".local" / "share"
    return base / "Divarscraper" / "divar-profile"


@contextmanager
def open_browser(path: Path):
    from playwright.sync_api import Error as PlaywrightError, sync_playwright
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    with sync_playwright() as pw:
        executable = chrome_path()
        if executable is None and not getattr(__import__("sys"), "frozen", False):
            # Source users may install the official Playwright Chromium separately.
            default = Path(pw.chromium.executable_path)
            if default.is_file():
                executable = default
        if executable is None:
            raise FileNotFoundError("مرورگر Chrome نصب نشده است؛ برنامه را از فایل نصبی جدید اجرا کنید.")
        # Browser-managed storage stays inside the user-specific profile.
        ctx = pw.chromium.launch_persistent_context(str(path), executable_path=str(executable), headless=False, chromium_sandbox=True, locale="fa-IR", viewport={"width": 1180, "height": 830})
        try:
            yield ctx
        finally:
            try:
                ctx.close()
            except PlaywrightError:
                # A user may already have closed the visible browser.
                pass


def check_stop(stop: Event):
    if stop.is_set():
        raise StopRequested()


def check_provider(page, status=None):
    if status in {401, 403, 429}:
        raise ProviderRestriction("دیوار دسترسی را محدود کرده است؛ استخراج متوقف شد. وضعیت حساب را در مرورگر بررسی کنید.")
    if status is not None and status >= 500:
        raise ProviderRestriction("سرویس دیوار موقتاً در دسترس نیست؛ بعداً دوباره تلاش کنید.")
    if not is_divar_url(page.url):
        raise ProviderRestriction("صفحه خارج از دامنه دیوار باز شد؛ عملیات متوقف شد.")
    if page.locator('iframe[src*="captcha"]:visible, iframe[src*="recaptcha"]:visible, iframe[src*="hcaptcha"]:visible').count():
        raise ProviderRestriction("درخواست تأیید انسانی مشاهده شد؛ استخراج متوقف شد.")
    # Only visible modal/heading notices; ordinary login navigation links are not barriers.
    notices = page.locator('h1:visible, h2:visible, [role="alert"]:visible, [role="dialog"]:visible').all_inner_texts()
    phrases = ("دسترسی محدود", "تعداد درخواست", "تلاش مجدد بعد", "تأیید کنید که ربات نیستید", "شما ربات نیستید", "کد تأیید را وارد", "شماره موبایل خود را وارد", "ابتدا وارد حساب")
    if any(phrase in notice for phrase in phrases for notice in notices):
        raise ProviderRestriction("دیوار نیازمند ورود یا تأیید است یا دسترسی را محدود کرده است؛ عملیات متوقف شد.")


def navigate(page, url, stop):
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    check_stop(stop)
    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=25000)
    except PlaywrightTimeout as exc:
        raise UnrecognizedPage("زمان بارگذاری صفحه از حد مجاز گذشت؛ نتایج قبلی محفوظ است.") from exc
    check_stop(stop)
    status = response.status if response else None
    check_provider(page, status)
    return status


def wait_for_login(path, done: Event, stop: Event, notify):
    """User enters mobile + OTP on divar.ir, not inside the application."""
    from time import monotonic
    with open_browser(path) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://divar.ir", wait_until="domcontentloaded", timeout=25000)
        notify("در پنجره دیوار، «دیوار من» را باز کنید و ورود را تمام کنید؛ سپس دکمه پایان ورود را بزنید.")
        deadline = monotonic() + 600
        while monotonic() < deadline:
            check_stop(stop)
            if done.is_set():
                return "پروفایل مرورگر ذخیره شد؛ اعتبار ورود در خود دیوار مشخص می‌شود."
            if not ctx.pages:
                raise StopRequested()
            ctx.pages[0].wait_for_timeout(200)
        raise UnrecognizedPage("مهلت ورود به پایان رسید. در صورت نیاز دوباره پنجره ورود را باز کنید.")


def collect_links(page, limit, stop, notify):
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    urls = []
    selector = 'a[href^="/v/"], a[href^="https://divar.ir/v/"]'
    try:
        page.locator(selector).first.wait_for(state="attached", timeout=12000)
    except PlaywrightTimeout:
        check_provider(page)
        text = page.locator("body").inner_text(timeout=3000)
        if any(x in text for x in ("آگهی‌ای پیدا نشد", "آگهی یافت نشد", "نتیجه‌ای یافت نشد", "آگهی‌ای یافت نشد")):
            return []
        raise UnrecognizedPage("آگهی قابل شناسایی نبود؛ ساختار صفحه یا عبارت جست‌وجو را بررسی کنید.")
    # Only a small bounded scan of rendered links, in order; no private APIs.
    for batch in range(5):
        check_stop(stop)
        check_provider(page)
        hrefs = page.locator(selector).evaluate_all("els => els.map(el => el.getAttribute('href'))")
        urls.extend(unique_listings(hrefs, urls))
        notify(f"{min(len(urls), limit)} لینک یکتا شناسایی شد.")
        if len(urls) >= limit or batch == 4:
            break
        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        check_stop(stop)
        page.wait_for_timeout(2000)
    return urls[:limit]


def parse_visible_listing(page, url, city):
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    try:
        page.locator("h1").first.wait_for(state="visible", timeout=8000)
    except PlaywrightTimeout:
        check_provider(page)
        return None
    check_provider(page)
    if canonical_listing_url(page.url) != url:
        return None
    title = page.locator("h1").first.inner_text(timeout=4000)
    if any(x in title for x in ("آگهی حذف شده", "آگهی مورد نظر", "صفحه یافت نشد")):
        return None
    # These are publicly rendered labels, not raw page payloads.
    fields = page.locator(".kt-unexpandable-row, .kt-group-row-item").evaluate_all("""rows => rows.map(row => [
        row.querySelector('.kt-unexpandable-row__title, .kt-group-row-item__title')?.innerText || '',
        row.querySelector('.kt-unexpandable-row__value, .kt-group-row-item__value')?.innerText || ''
    ])""")
    return Listing.from_visible(url, title, city, fields)


def extract(path, city, query, limit, stop, notify, on_item, on_progress):
    if not 1 <= limit <= MAX_LISTINGS:
        raise ValueError("تعداد آگهی‌ها خارج از محدوده است.")
    url = search_url(city, query)
    with open_browser(path) as ctx:
        search = ctx.pages[0] if ctx.pages else ctx.new_page()
        status = navigate(search, url, stop)
        if status is not None and status >= 400:
            raise UnrecognizedPage("جست‌وجو در دیوار در دسترس نیست؛ شهر یا عبارت جست‌وجو را بررسی کنید.")
        urls = collect_links(search, limit, stop, notify)
        detail = ctx.new_page() if urls else None
        saved = 0
        for index, listing_url in enumerate(urls, 1):
            check_stop(stop)
            status = navigate(detail, listing_url, stop)
            if status not in (404, 410):
                listing = parse_visible_listing(detail, listing_url, city)
                if listing:
                    on_item(listing)
                    saved += 1
            on_progress(index, len(urls), saved)
            if index < len(urls):
                # Conservative, sequential browsing; stop promptly when asked.
                if stop.wait(2.0):
                    raise StopRequested()
        return f"پایان بررسی: {len(urls)} آگهی، {saved} نتیجه ذخیره شد."
