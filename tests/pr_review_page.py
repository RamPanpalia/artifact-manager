"""Browser test for the PR review template: your own PR (Issue + Fix) and someone else's (review comments).

Run: python tests/pr_review_page.py (optionally set PLAYWRIGHT_CHROMIUM_PATH).
"""
import os
from pathlib import Path
import sys
import tempfile
import threading

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from artifact_manager.catalog import Catalog
from artifact_manager.server import make_server
from artifact_manager.comments.storage import Comments


def open_page(context, base, page_id, errors):
    page = context.new_page()
    page.on('console', lambda m: m.type == 'error' and not m.location['url'].endswith('/favicon.ico')
            and errors.append((page_id, m.text)))
    page.on('pageerror', lambda e: errors.append((page_id, str(e))))
    page.goto(f'{base}/?page=pr-review/{page_id}')
    expect(page).to_have_url(f'{base}/pages/pr-review/{page_id}.html')
    expect(page.locator('li.item')).to_have_count(2)
    # No bulk selection: no checkboxes, no selection bar, no "Selected" filter.
    expect(page.locator('li.item input[type=checkbox]')).to_have_count(0)
    expect(page.locator('#selbar')).to_have_count(0)
    expect(page.locator('#fStatus [data-v="selected"]')).to_have_count(0)
    return page


def copied(page, item):
    page.locator(f'#item-{item} [data-copy="item"]').click()
    expect(page.locator(f'#item-{item} [data-copy="item"]')).to_have_text('Copied')
    # The Windows clipboard returns CRLF line breaks.
    return page.evaluate('navigator.clipboard.readText()').replace('\r\n', '\n')


def check_own(context, base, errors):
    page = open_page(context, base, 'self', errors)
    card = page.locator('#item-c1')
    expect(card.locator('.lbl')).to_have_text(['Issue', 'Fix'])
    expect(page.locator('#fStatus button')).to_have_text(['All', 'Open', 'In progress', 'Resolved', 'Ignored'])
    expect(page.locator('#progressLine')).to_contain_text('in progress')
    assert copied(page, 'c1') == ('Issue: A retry can send the same digest twice.\n\n'
                                  'Fix: Reuse a delivery key for each recipient and issue.')
    # Card actions replace the bulk bar.
    card.get_by_role('button', name='Resolve').click()
    expect(card.get_by_role('button', name='Reopen')).to_be_visible()
    # Asking for a change is a comment on the item.
    card.get_by_role('button', name='Comment').click()
    page.locator('#c-page-text').fill('Make the change.')
    page.locator('#c-page-send').click()
    expect(page.locator('.c-card')).to_contain_text('Make the change.')
    page.reload()
    expect(page.locator('#item-c1')).to_have_attribute('data-status', 'resolved')
    expect(page.locator('#item-c1 .cnt')).to_have_text('1')
    page.close()


def check_others(context, base, errors):
    page = open_page(context, base, 'teammate', errors)
    expect(page.locator('#item-c1 .lbl')).to_have_text(['Comment', 'Suggestion'])
    expect(page.locator('#item-c2 .lbl')).to_have_text(['Comment'])  # the suggestion is optional
    expect(page.locator('#fStatus button')).to_have_text(['All', 'Open', 'Resolved', 'Ignored'])
    expect(page.locator('#progressLine')).not_to_contain_text('in progress')
    expect(page.locator('#prMeta')).to_contain_text('example/reading-tools#57')
    # Copy gives GitHub markdown, ready to paste as a review comment.
    assert copied(page, 'c2') == ('Please add a test showing that saving the same preferences '
                                  'does not enqueue another notification.')
    text = copied(page, 'c1')
    assert text.startswith('Can we keep the previous setting'), text
    assert '\n\n**Suggestion:** Only update `enabled` when the request includes it:\n\n```python\n' in text, text
    page.locator('#item-c2').get_by_role('button', name='Ignore').click()
    expect(page.locator('#item-c2').get_by_role('button', name='Restore')).to_be_visible()
    page.reload()
    expect(page.locator('#item-c2')).to_have_attribute('data-status', 'ignored')
    page.close()


def main():
    with tempfile.TemporaryDirectory() as workspace:
        root = Path(workspace)
        server = make_server(0, Catalog(root / 'templates'), Comments(root / 'comments.sqlite3'))
        server.RequestHandlerClass.log_message = lambda *args: None
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_PATH') or None)
                try:
                    base = f'http://127.0.0.1:{server.server_port}'
                    context = browser.new_context(viewport={'width': 1440, 'height': 900})
                    context.grant_permissions(['clipboard-read', 'clipboard-write'], origin=base)
                    context.add_init_script("localStorage.setItem('cf-author', 'Reviewer')")
                    errors = []
                    check_own(context, base, errors)
                    check_others(context, base, errors)
                    assert not errors, errors
                finally:
                    browser.close()
        finally:
            server.shutdown()
            worker.join()
    print('PR review page checks passed.')


if __name__ == '__main__':
    main()
