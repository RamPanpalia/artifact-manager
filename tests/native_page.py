"""Full-page Chromium comparison and native viewer integration test.

Run: python tests/native_page.py (optionally set PLAYWRIGHT_CHROMIUM_PATH).
"""
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from artifact_manager.catalog import Catalog
from artifact_manager.server import make_server
from artifact_manager.comments.storage import Comments

VIEWER = ROOT / 'research/confluence-docs/assets/viewer'
PATH = '/pages/confluence-doc/sample.html'
PAGE = dict(kind='doc', doc='sample', file=PATH[1:], group='Samples', title='Sample page')


def original(route):
    path = urlsplit(route.request.url).path
    if path == PATH:
        # Substitute sample prose and metadata only. All original structure, styles,
        # and dynamically assembled controls come from the research viewer.
        html = (VIEWER / 'template.html').read_text(encoding='utf-8')
        html = html.replace('Page template', 'Sample page').replace('Page title', 'Sample page')
        html = html.replace('Templates', 'Samples').replace('data-doc="template"', 'data-doc="sample"')
        html = re.sub(r'data-author="[^"]*" data-updated="[^"]*"', 'data-author="Reviewer"', html)
        html = re.sub(r'Copy this file,.*?per <code>data-doc</code>\.',
                      'This sample shows the formatting and review controls available on a page.', html)
        html = html.replace('ensure_phone_verified(form_response)', 'example()')
        route.fulfill(body=html, content_type='text/html; charset=utf-8')
    elif path == '/api/versions':
        route.fulfill(json={**PAGE, 'versions': [dict(v=i, date=f'2026-01-0{i}T12:00:00Z') for i in (1, 2)]})
    elif path in ('/api/pages', '/api/comments', '/api/leases'):
        route.fulfill(json={'/api/pages': [PAGE], '/api/comments': [], '/api/leases': {}}[path])
    elif path[1:] in {'confluence.css', 'confluence.js', 'diff.js', 'resize.js', 'sidebar.js', 'openai-blossom-white.svg'}:
        route.fulfill(path=VIEWER / path[1:])
    else:
        route.fulfill(status=404)


def check(browser, base):
    opts = dict(viewport={'width': 1440, 'height': 900}, color_scheme='light', locale='en-US', timezone_id='UTC')
    actual = browser.new_page(**opts)
    reference = browser.new_page(**opts)
    reference.route('http://original.localhost/**', original)
    for page in (actual, reference):
        page.add_init_script("localStorage.setItem('cf-author', 'Reviewer')")
    for entry in ('/?page=confluence-doc/sample', PATH):
        actual.goto(base + entry)
        expect(actual).to_have_url(base + PATH)
        expect(actual.locator('.cf-title')).to_have_text(PAGE['title'])
        expect(actual.locator('iframe, #navigation, #artifact')).to_have_count(0)
    reference.goto('http://original.localhost' + PATH)
    for page in (reference, actual):
        expect(page.locator('#side-pages a.on')).to_have_text('Sample page')
        expect(page.locator('#cf-meta a').first).to_have_text('Page history')
        expect(page.locator('#c-list')).to_contain_text('No open comments')
    for theme in ('light', 'dark'):
        if theme == 'dark':
            for page in (reference, actual):
                page.locator('#theme-btn').click()
                page.mouse.move(0, 0)
                expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
        buttons = '.cf-top button'
        assert actual.locator(buttons).all_inner_texts() == reference.locator(buttons).all_inner_texts()
        for selector in ('.cf-top', '#cf-side', '.cf-main', '#c-panel', *[
                '#' + id_ for id_ in reference.locator(buttons).evaluate_all('(bs) => bs.map(b => b.id)')]):
            assert actual.locator(selector).bounding_box() == reference.locator(selector).bounding_box(), (theme, selector)
        # Unmasked, full document (including below-fold formatting and all chrome).
        snapshots = [p.screenshot(full_page=True, animations='disabled') for p in (reference, actual)]
        assert snapshots[0] == snapshots[1], f'{theme}: full-page pixels differ from research viewer'

    actual.locator('#diff-btn').click()
    expect(actual.locator('#content ins.diff').first).to_contain_text('review controls')
    actual.locator('#cf-meta').get_by_text('Page history').click()
    expect(actual.locator('#side-versions')).to_contain_text('v1')
    expect(actual.locator('#content')).to_contain_text('Initial sample')
    actual.goto(base + PATH)
    # The original viewer disables text comments while changes are shown.
    actual.locator('#diff-btn').click()
    expect(actual.locator('#diff-btn')).to_have_attribute('aria-pressed', 'false')
    actual.get_by_role('heading', name='Heading', exact=True).dblclick(position={'x': 10, 'y': 12})
    actual.locator('#ic-fab').click()
    expect(actual.locator('#ic-quote')).to_have_text('Heading')
    actual.locator('#ic-text').fill('Check this heading')
    actual.locator('#ic-save').click()
    card = actual.locator('.c-card').filter(has_text='Check this heading')
    card.get_by_role('button', name='Reply', exact=True).click()
    box = card.locator('.c-replybox.open')
    actual.set_viewport_size({'width': 1440, 'height': 640})
    area = box.locator('textarea')
    area.fill('A longer reply\n' * 35)  # grows past the textarea's height cap
    area.press('End')
    area.press('x')
    expect(area).to_be_focused()
    actual.wait_for_function('''() => {
      const a = document.activeElement;
      return a.getBoundingClientRect().bottom <= document.querySelector('.c-compose').getBoundingClientRect().top &&
        a.scrollHeight - a.clientHeight - a.scrollTop <= 2;
    }''', timeout=3500)
    area.fill('Checked it')
    box.get_by_role('button', name='Reply', exact=True).click()
    expect(card.locator('.c-reply .c-body')).to_have_text('Checked it')
    reaction = card.locator('.c-reply').get_by_role('button', name='React 👍', exact=True)
    reaction.click()
    expect(reaction).to_have_text('👍 1')
    actual.reload()
    expect(reaction).to_have_attribute('aria-pressed', 'true')
    reaction.click()
    expect(reaction).to_have_attribute('aria-pressed', 'false')
    expect(actual.locator('mark.ic-mark')).to_have_text('Heading')
    expect(card.locator('.c-reply .c-body')).to_have_text('Checked it')


def main():
    if not VIEWER.is_dir():
        print('Skipped: compares with the original templates in research/, which are private and not in this checkout.')
        return
    with tempfile.TemporaryDirectory() as workspace:
        root = Path(workspace)
        with make_server(0, Catalog(root / 'templates'), Comments(root / 'comments.sqlite3')) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_PATH') or None)
                    try:
                        check(browser, f'http://127.0.0.1:{server.server_port}')
                    finally:
                        browser.close()
            finally:
                server.shutdown()
                worker.join()
    print('Native page checks passed.')


if __name__ == '__main__':
    main()
