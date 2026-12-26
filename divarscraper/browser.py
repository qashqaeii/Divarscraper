"""Isolated visible browser for user session preview and bounded public listing collection."""
from contextlib import contextmanager
import os
import tempfile
from pathlib import Path
from threading import Event

from .listings import MAX_LISTINGS, Listing, is_divar_url, search_url, unique_listings, canonical_listing_url, validate_results_url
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
        raise ProviderRestriction("دیوار دسترسی را محدود کرده است؛ استخراج متوقف شد. وضعیت حساب را در تنظیمات بررسی کنید.")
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

def extract_phone_from_page(page):
    """کلیک روی دکمه اطلاعات تماس و خواندن شماره از لینک tel:"""
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    print("[contact-debug] Starting contact button check", flush=True)
    try:
        # ۱) پیدا کردن دکمه اصلی با کلاس اختصاصی (بدون :has-text تا دکمه دسترس‌پذیری انتخاب نشود)
        btn = page.locator('button.post-actions__get-contact:visible').first
        count = btn.count()
        print(f"[contact-debug] Contact button count: {count}", flush=True)
        if count == 0:
            print("[contact-debug] Skipped click: button not found", flush=True)
            return None

        print(
            f"[contact-debug] Button visible={btn.is_visible()}, enabled={btn.is_enabled()}",
            flush=True,
        )
        print("[contact-debug] Attempting contact button click", flush=True)

        # ۲) کلیک روی دکمه
        btn.click(timeout=5000)
        print("[contact-debug] Contact button click returned successfully", flush=True)

        # ۳) صبر برای نمایش شماره
        page.wait_for_timeout(1500)

        # ۴) خواندن لینک tel:
        tel_link = page.locator('a[href^="tel:"]').first
        tel_count = tel_link.count()
        print(f"[contact-debug] tel: link count: {tel_count}", flush=True)
        if tel_count == 0:
            print("[contact-debug] No tel: link found after click", flush=True)
            return None

        href = tel_link.get_attribute("href")
        print(
            f"[contact-debug] tel: href present={bool(href)}, "
            f"valid_prefix={bool(href and href.startswith('tel:'))}",
            flush=True,
        )
        if href and href.startswith("tel:"):
            return href.replace("tel:", "").strip()
        return None

    except PlaywrightTimeout as exc:
        print(f"[contact-debug] Playwright timeout:\n{exc}", flush=True)
        return None
    except Exception as exc:
        first_line = str(exc).splitlines()[0] if str(exc) else "(no message)"
        print(f"[contact-debug] {type(exc).__name__}: {first_line}", flush=True)
        return None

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


def _browser_cookies(session):
    from .divar_auth import COOKIE_DOMAINS, COOKIE_NAMES
    import time
    cookies = []
    for c in session.cookies:
        if c.get("domain") not in COOKIE_DOMAINS or c.get("name") not in COOKIE_NAMES:
            continue
        if c.get("expires") is not None and c["expires"] <= time.time():
            continue
        cookie = {k: c[k] for k in ("name", "value", "domain", "path")}
        cookie["httpOnly"] = bool(c.get("http_only"))
        cookie["secure"] = bool(c.get("secure"))
        if c.get("expires") is not None:
            cookie["expires"] = c["expires"]
        if c.get("same_site") in ("Lax", "Strict", "None"):
            cookie["sameSite"] = c["same_site"]
        # Never change host-only cookie scope or copy a cookie to another domain.
        if not c.get("domain_specified") and cookie["domain"].startswith("."):
            continue
        cookies.append(cookie)
    return cookies


def _snapshot(context, session):
    from .divar_auth import COOKIE_DOMAINS, COOKIE_NAMES
    import time
    cookies = []
    for c in context.cookies():
        if c["domain"] not in COOKIE_DOMAINS or c["name"] not in COOKIE_NAMES or not c["value"]:
            continue
        expires = c.get("expires", -1)
        if expires >= 0 and expires <= time.time():
            continue
        cookies.append(dict(name=c["name"], value=c["value"], domain=c["domain"], path=c["path"],
                            expires=expires if expires >= 0 else None, secure=c.get("secure", False),
                            domain_specified=c["domain"].startswith("."), http_only=c.get("httpOnly", False),
                            same_site=c.get("sameSite")))
    if any(c["name"] == "sAccessToken" for c in cookies):
        fresh = session.with_cookies(sorted(cookies, key=lambda c: (c["name"], c["domain"], c["path"])))
        if session.same_identity(fresh) and fresh.has_usable_access():
            return fresh
    return None


@contextmanager
def _extraction_browser(path, session=None, on_session=None):
    if session is None:
        with open_browser(path) as context:
            yield context
        return
    # Fresh isolated browser for this specific explicit session; no old profile
    # or other account can leak into the run. Only server-issued cookies enter it.
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix="divar-run-", dir=path.parent) as temp:
        with open_browser(Path(temp)) as context:
            cookies = _browser_cookies(session)
            if not any(c["name"] == "sAccessToken" for c in cookies):
                raise ProviderRestriction("نشست قابل استفاده نیست؛ از تنظیمات، اعتبار آن را بررسی کنید.")
            context.add_cookies(cookies)
            # Do not silently continue as a guest if Chromium rejected the access cookies.
            expected = {(c["name"], c["value"], c["domain"], c["path"])
                        for c in cookies if c["name"] == "sAccessToken"}
            received = {(c["name"], c["value"], c["domain"], c["path"])
                        for c in context.cookies() if c["name"] == "sAccessToken"}
            if not expected.issubset(received):
                raise ProviderRestriction("مرورگر کوکی نشست را نپذیرفت. لطفاً نشست را بررسی کنید.")
            try:
                yield context
            finally:
                # The browser can legitimately refresh its own credentials while
                # browsing; retain only the same account's allowlisted cookies.
                if on_session is not None:
                    try:
                        fresh = _snapshot(context, session)
                    except Exception:
                        fresh = None
                    if fresh is not None:
                        on_session(fresh)



def open_account_browser(path, session, stop, notify, on_session=None):
    """Open the site with the explicitly selected session, before the first navigation.

    Stay open until the user closes Chromium or asks to stop. No login actions are
    performed by the browser worker. Save only same-account session updates.
    """
    from playwright.sync_api import Error as PlaywrightError
    last = session

    def capture(fresh):
        nonlocal last
        if on_session is not None and last.same_identity(fresh) and fresh.cookies != last.cookies:
            on_session(fresh)
            last = fresh

    check_stop(stop)
    with _extraction_browser(path, session, capture) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        check_stop(stop)
        notify("در حال باز کردن دیوار با نشست انتخاب‌شده…")
        try:
            response = page.goto("https://divar.ir/s/tehran", wait_until="domcontentloaded", timeout=25000)
        except PlaywrightError:
            if stop.is_set() or page.is_closed():
                return "مرورگر بسته شد؛ نشست محلی برای استفاده بعدی محفوظ است."
            raise
        if response is not None and response.status >= 400:
            raise ProviderRestriction("دیوار صفحه را باز نکرد؛ نشست و ارتباط اینترنت را بررسی کنید.")
        if not is_divar_url(page.url):
            raise ProviderRestriction("مرورگر به خارج از دامنه دیوار هدایت شد.")
        notify("دیوار با نشست ذخیره‌شده باز شد؛ برای شروع استخراج، پنجره مرورگر را ببندید.")
        # Playwright's sync loop must be pumped to see a window being closed.
        # Capture legitimate refreshes while the window is alive.
        while not stop.is_set():
            try:
                pages = ctx.pages
                if not pages:
                    break
                fresh = _snapshot(ctx, last)
                if fresh is not None:
                    capture(fresh)
                pages[0].wait_for_timeout(500)
            except PlaywrightError:
                if not ctx.pages or all(p.is_closed() for p in ctx.pages):
                    break
                raise
    return "مرورگر بسته شد؛ نشست محلی برای استفاده بعدی محفوظ است."



def extract(path, city, query, limit, stop, notify, on_item, on_progress, session=None, on_session=None, contact_lookup=None, *, results_url=None):
    if not 1 <= limit <= MAX_LISTINGS:
        raise ValueError("تعداد آگهی‌ها خارج از محدوده است.")
    if results_url is None:
        url = search_url(city, query)
    else:
        url, city = validate_results_url(results_url)
        
    with _extraction_browser(path, session, on_session) as ctx:
        search = ctx.pages[0] if ctx.pages else ctx.new_page()
        status = navigate(search, url, stop)
        if status is not None and status >= 400:
            raise UnrecognizedPage("جست‌وجو در دیوار در دسترس نیست؛ شهر یا عبارت جست‌وجو را بررسی کنید.")
        urls = collect_links(search, limit, stop, notify)
        detail = ctx.new_page() if urls else None
        saved = 0
        last = session
        for index, listing_url in enumerate(urls, 1):
            check_stop(stop)
            status = navigate(detail, listing_url, stop)
            if status not in (404, 410):
                listing = parse_visible_listing(detail, listing_url, city)
                print(f"[contact-debug] Listing {index}/{len(urls)} parsed={listing is not None}", flush=True)
                if listing:
                    phone = extract_phone_from_page(detail)
                    print(f"[contact-debug] Contact result: phone_found={bool(phone)}", flush=True)
                    if phone:
                        listing = listing.with_contact(phone, "ok", "")
                    on_item(listing)
                    saved += 1
            on_progress(index, len(urls), saved)
            if last is not None and on_session is not None:
                from playwright.sync_api import Error as PlaywrightError
                try:
                    fresh = _snapshot(ctx, last)
                except PlaywrightError:
                    fresh = None
                if fresh is not None and fresh != last:
                    on_session(fresh)
                    last = fresh
            if index < len(urls):
                # Conservative, sequential browsing; stop promptly when asked.
                if stop.wait(2.0):
                    raise StopRequested()
        return f"پایان بررسی: {len(urls)} آگهی، {saved} نتیجه ذخیره شد."
