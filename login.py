import os
from pathlib import Path

from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

LOGIN_URL = "https://cp.beget.com/login"
PROFILE_DIR = Path(__file__).parent / "profile"


def do_login(page):
    load_dotenv()
    login = os.environ["BEGET_LOGIN"]
    password = os.environ["BEGET_PASSWORD"]

    page.goto(LOGIN_URL)
    if "/login" not in page.url:
        print(f"Уже залогинены. URL: {page.url}")
        return

    page.fill('input[st="input-login-login"]', login)
    page.fill('input[st="input-login-password"]', password)
    page.click('button[st="button-login-submit"]')
    page.wait_for_url(lambda url: "/login" not in url, timeout=30000)
    print(f"Залогинились. URL: {page.url}")


def main():
    PROFILE_DIR.mkdir(exist_ok=True)
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=False,
            viewport={"width": 1280, "height": 800},
        )
        page = context.pages[0] if context.pages else context.new_page()
        do_login(page)
        print(f"Профиль сохранён в: {PROFILE_DIR}")
        context.close()


if __name__ == "__main__":
    main()
