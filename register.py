import argparse
import csv
import random
import re
import string
import sys
import time
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from playwright.sync_api import sync_playwright

from login import do_login

PROJECT_DIR = Path(__file__).parent
PROFILE_DIR = PROJECT_DIR / "profile"
MAIL_URL = "https://cp.beget.com/mail"

DELAY_ACTION = (0.8, 2.0)
DELAY_MAILBOX = (5.0, 12.0)


class BegetUIError(Exception):
    pass


def pause(rng=DELAY_ACTION):
    time.sleep(random.uniform(*rng))


def confirm(step_mode, label):
    print(f"[{label}]")
    if step_mode:
        input("  нажми Enter, чтобы продолжить... ")


def generate_password(length=12):
    specials = "!@*"
    required = [
        random.choice(string.ascii_uppercase),
        random.choice(string.ascii_lowercase),
        random.choice(string.digits),
        random.choice(specials),
    ]
    pool = string.ascii_letters + string.digits + specials
    rest = [random.choice(pool) for _ in range(length - len(required))]
    chars = required + rest
    random.shuffle(chars)
    return "".join(chars)


def make_output_dir(domain, append):
    today = datetime.now().strftime("%d%m%Y")
    domain_part = domain.replace(".", "-")
    base = f"{domain_part}{today}"

    if append:
        pattern = re.compile(rf"^{re.escape(domain_part)}\d{{8}}(-\d+)?$")
        candidates = [
            d for d in PROJECT_DIR.iterdir() if d.is_dir() and pattern.match(d.name)
        ]
        if candidates:
            return max(candidates, key=lambda d: d.stat().st_mtime)
        out = PROJECT_DIR / base
        out.mkdir(parents=True, exist_ok=True)
        return out

    out = PROJECT_DIR / base
    suffix = 0
    while out.exists():
        suffix += 1
        out = PROJECT_DIR / f"{base}-{suffix}"
    out.mkdir(parents=True)
    return out


def load_existing_records(out_dir):
    csv_path = out_dir / "mailboxes.csv"
    if not csv_path.exists():
        return []
    with csv_path.open("r", newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    if rows and rows[0] == ["email", "password"]:
        rows = rows[1:]
    return [tuple(r) for r in rows]


def ask_user_inputs():
    domain = input("Шаг 1. Домен (формат site.com, без www): ").strip().lower()
    if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", domain):
        sys.exit(f"Некорректный домен: {domain!r}")
    prefix = input("Шаг 2. Префикс имени ящика (например info): ").strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]+", prefix):
        sys.exit(f"Некорректный префикс: {prefix!r}")
    count_raw = input("Шаг 3. Количество ящиков для регистрации: ").strip()
    if not count_raw.isdigit() or int(count_raw) <= 0:
        sys.exit(f"Количество должно быть положительным целым, получено: {count_raw!r}")
    return domain, prefix, int(count_raw)


def safe_goto(page, url, attempts=3):
    last_error = None
    for i in range(1, attempts + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            return
        except Exception as e:
            last_error = e
            print(f"  попытка {i}/{attempts} не удалась: {e.__class__.__name__}")
            if i < attempts:
                time.sleep(5)
    raise last_error


def goto_mail(page, step):
    confirm(step, "Шаг 4: переход на страницу почты cp.beget.com/mail")
    page.bring_to_front()
    print(f"  goto {MAIL_URL}")
    safe_goto(page, MAIL_URL)
    print(f"  URL: {page.url}")
    pause()
    if "/login" in page.url:
        print("  не залогинены — запускаем авторизацию из login.py")
        do_login(page)
        pause()
        safe_goto(page, MAIL_URL)
        pause()
        if "/login" in page.url:
            sys.exit("Авторизация не удалась — проверь логин/пароль в .env")


def open_domain(page, domain, step):
    confirm(step, f"Шаг 5: открываем домен {domain}")
    page.get_by_text(domain, exact=True).first.click()
    page.wait_for_selector('input[st="input-mail-settings-email-name"]', timeout=30000)
    pause()


def existing_emails(page, domain):
    pause()
    links = page.query_selector_all('a[st^="link-mail-settings-edit-"]')
    emails = set()
    href_pattern = re.compile(r"^/mail/([^/]+)/settings$")
    domain_suffix = f"@{domain.lower()}"
    for el in links:
        href = el.get_attribute("href") or ""
        m = href_pattern.match(href)
        if m and m.group(1).lower().endswith(domain_suffix):
            emails.add(m.group(1).lower())
    return emails


def next_free_name(prefix, domain, taken, start):
    n = start
    while f"{prefix}{n}@{domain}".lower() in taken:
        n += 1
    return f"{prefix}{n}", n


def create_mailbox(page, name, email, password, step):
    confirm(step, f"Шаг 6: вводим имя {name}")
    page.fill('input[st="input-mail-settings-email-name"]', name)
    pause()
    confirm(step, "Шаг 7: вводим пароль и жмём Создать")
    page.fill('input[st="input-mail-settings-email-password"]', password)
    pause()
    page.click('button[st="button-mail-settings-create"]')
    success = page.locator(f'a[href="/mail/{email}/settings"]')
    error_sels = ('.v-snackbar__content', '[role="alert"]')
    deadline = time.time() + 30
    while time.time() < deadline:
        if success.count() > 0:
            pause()
            return
        for sel in error_sels:
            loc = page.locator(sel)
            if loc.count() > 0 and loc.first.is_visible():
                msg = (loc.first.inner_text() or "").strip()
                if msg:
                    raise BegetUIError(msg)
        time.sleep(0.3)
    raise BegetUIError("ящик не появился в списке за 30 секунд")


def open_mailbox(page, email, step):
    confirm(step, f"Шаг 8a: открываем ящик {email} из списка")
    page.click(f'a[href="/mail/{email}/settings"]')
    page.wait_for_selector(
        'input[st="checkbox-mail-settings-filter-status"]', timeout=30000
    )
    pause()


def spam_filter_is_on(page):
    classes = page.locator(
        '.v-selection-control__wrapper:has(input[st="checkbox-mail-settings-filter-status"]) .v-switch__track'
    ).get_attribute("class") or ""
    return "bg-success" in classes


def disable_spam_filter(page, step):
    confirm(step, "Шаг 8: отключаем спам-фильтр")
    if not spam_filter_is_on(page):
        print("  фильтр уже отключён")
        return
    page.locator(
        '.v-selection-control__wrapper:has(input[st="checkbox-mail-settings-filter-status"])'
    ).click()
    deadline = time.time() + 5
    while time.time() < deadline:
        if not spam_filter_is_on(page):
            pause()
            return
        time.sleep(0.3)
    sys.exit("Не удалось отключить спам-фильтр (bg-success остался на v-switch__track)")


def go_back(page, step):
    confirm(step, "Шаг 9: возврат к списку ящиков")
    page.locator('[st="common-back-button"]:visible').first.click()
    page.wait_for_selector('input[st="input-mail-settings-email-name"]', timeout=30000)
    pause()


def save_records(out_dir, records):
    csv_path = out_dir / "mailboxes.csv"
    xlsx_path = out_dir / "mailboxes.xlsx"
    txt_path = out_dir / "mailboxes.txt"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["email", "password"])
        w.writerows(records)
    wb = Workbook()
    ws = wb.active
    ws.title = "mailboxes"
    ws.append(["email", "password"])
    for r in records:
        ws.append(list(r))
    wb.save(xlsx_path)
    with txt_path.open("w", encoding="utf-8") as f:
        for email, password in records:
            f.write(f"{email}:pop3.beget.com:110:{email}:{password}\n")


def main():
    parser = argparse.ArgumentParser(description="Массовая регистрация почт на Beget")
    parser.add_argument(
        "--step", action="store_true", help="пошаговый режим с подтверждениями"
    )
    parser.add_argument(
        "--append",
        action="store_true",
        help="дописывать в существующую папку этого домена вместо новой",
    )
    args = parser.parse_args()
    step = args.step

    domain, prefix, count = ask_user_inputs()
    out_dir = make_output_dir(domain, args.append)
    records = load_existing_records(out_dir) if args.append else []
    if records:
        print(f"Папка результатов: {out_dir} (дописываем к {len(records)} записям)\n")
    else:
        print(f"Папка результатов: {out_dir}\n")

    next_n = 1

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=False,
            viewport={"width": 1280, "height": 800},
        )
        page = context.pages[0] if context.pages else context.new_page()

        goto_mail(page, step)
        open_domain(page, domain, step)

        for i in range(count):
            taken = existing_emails(page, domain)
            name, next_n = next_free_name(prefix, domain, taken, start=next_n)
            email = f"{name}@{domain}"
            password = generate_password()
            print(f"\n[{i + 1}/{count}] создаём {email}  pw={password}")
            try:
                create_mailbox(page, name, email, password, step)
                open_mailbox(page, email, step)
                disable_spam_filter(page, step)
                records.append((email, password))
                save_records(out_dir, records)
                go_back(page, step)
            except BegetUIError as e:
                print(f"  ! Beget UI: {e}. Пропускаем ящик, переоткрываем папку домена.")
                safe_goto(page, MAIL_URL)
                open_domain(page, domain, step)
            next_n += 1
            if i < count - 1:
                delay = random.uniform(*DELAY_MAILBOX)
                print(f"  пауза перед следующим ящиком: {delay:.1f} с")
                time.sleep(delay)

        print(f"\nГотово. Создано: {len(records)}. Файлы: {out_dir}")
        input("Браузер остаётся открытым. Нажми Enter, чтобы закрыть... ")
        context.close()


if __name__ == "__main__":
    main()
