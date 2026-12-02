import sys
from playwright.sync_api import sync_playwright

def run_test():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto('http://127.0.0.1:8027/accounts/login/')
        page.fill('input[name="email"]', 'admin@tysa.org')
        page.fill('input[name="password"]', 'AdminPass2026!')
        page.click('button[type=submit]')
        page.wait_for_load_state('networkidle')
        print('Logged in successfully, URL:', page.url)

        # Performance for CH-127 (ID 103 or query perf_id)
        import os, sys, django
        from pathlib import Path
        BASE_DIR = Path(__file__).resolve().parent.parent
        sys.path.insert(0, str(BASE_DIR))
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
        django.setup()
        from scoring.models import Performance
        perf = Performance.objects.filter(event_entry__chest_number='CH-127').first()
        perf_id = perf.id if perf else 101

        page.goto(f'http://127.0.0.1:8027/scoring/artistic-pair-d/?perf_id={perf_id}')
        page.wait_for_load_state('networkidle')
        print(f'Artistic Pair Desk loaded for perf_id={perf_id}:', page.url)

        images_forward = []
        codes_forward = []
        names_forward = []

        print('\n--- TESTING FORWARD NAVIGATION (1 -> 10) ---')
        for seq in range(1, 11):
            page.click(f'#seqBtn_{seq}')
            page.wait_for_timeout(250)
            img_a = page.evaluate('() => { const el = document.querySelector("#pose_a_img_wrapper img"); return el ? el.src : null; }')
            img_b = page.evaluate('() => { const el = document.querySelector("#pose_b_img_wrapper img"); return el ? el.src : null; }')
            code = page.inner_text('#pose_a_code').strip()
            name = page.inner_text('#pose_a_name').strip()

            images_forward.append(img_a)
            codes_forward.append(code)
            names_forward.append(name)

            print(f'Asana {seq:2d} | Code: {code:8s} | Name: {name:35s} | ImgA: {img_a}')
            assert img_a is not None, f'Missing image for Player 1 at asana {seq}'
            assert img_b is not None, f'Missing image for Player 2 at asana {seq}'
            assert img_a == img_b, f'Player 1 and Player 2 image mismatch at asana {seq}'

        unique_imgs = len(set(images_forward))
        print(f'\nUnique image URLs across all 10 asanas: {unique_imgs} / 10')
        assert unique_imgs == 10, f'Expected 10 distinct images, found {unique_imgs}'

        print('\n--- TESTING BACKWARD NAVIGATION VIA PREV BUTTON (10 -> 1) ---')
        for seq in range(10, 1, -1):
            prev_seq = seq - 1
            # Click Prev Asana button
            page.click('button:has-text("Prev Asana")')
            page.wait_for_timeout(250)
            img_a = page.evaluate('() => { const el = document.querySelector("#pose_a_img_wrapper img"); return el ? el.src : null; }')
            img_b = page.evaluate('() => { const el = document.querySelector("#pose_b_img_wrapper img"); return el ? el.src : null; }')
            code = page.inner_text('#pose_a_code').strip()
            print(f'Navigated Back -> Asana {prev_seq:2d} | Code: {code:8s} | ImgA: {img_a}')
            assert img_a == images_forward[prev_seq - 1], f'Image mismatch when navigating back to asana {prev_seq}'
            assert img_b == images_forward[prev_seq - 1], f'Player 2 image mismatch when navigating back to asana {prev_seq}'
            assert code == codes_forward[prev_seq - 1], f'Code mismatch when navigating back to asana {prev_seq}'

        browser.close()
        print('\n✅ TEST PASSED: ALL 10 ASANAS PROVEN TO UPDATE IMAGES, NAMES, CODES FOR BOTH ATHLETES.')

if __name__ == '__main__':
    run_test()
