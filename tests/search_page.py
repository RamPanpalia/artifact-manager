"""Browser test for the search window: opening it on every kind of page, searching, and landing on the text.

Run: python tests/search_page.py [check ...] (optionally set PLAYWRIGHT_CHROMIUM_PATH). Naming checks, such as
check_keys, runs only those.
"""
import json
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

SHORTCUT = 'Control+Shift+F'
FILLER = '<p>Filler.</p>' * 80
SAMPLE = '/pages/confluence-doc/sample.html'
PLAN = '/pages/confluence-doc/rollout.html'


def write_pages(root):
    """A Confluence doc whose heading is also in its sidebar, and a page of a template of the user's own."""
    folder = root / 'templates' / 'confluence-doc'
    folder.mkdir(parents=True)
    sample = (ROOT / 'artifact_manager/templates/confluence-doc/sample.html').read_text(encoding='utf-8')
    start, end = sample.index('<div id="content">') + len('<div id="content">'), sample.index('<aside class="c-panel"')
    content = (f'<h2>Start</h2>{FILLER}<h2>Quokka migration</h2><p>Move the 🎉 quokkas <b>twice</b> &lt;i&gt;.</p>{FILLER}'
               '</div></div></main>')
    (folder / 'rollout.html').write_text(sample[:start] + content + sample[end:], encoding='utf-8')
    (folder / 'template.json').write_text(json.dumps({'pages': [
        {'id': 'rollout', 'title': 'Rollout plan', 'file': 'rollout.html'}]}), encoding='utf-8')
    notes = root / 'templates' / 'notes'
    notes.mkdir()
    (notes / 'demo.html').write_text(f'<h1>Notes</h1>{FILLER}<p>A narwhal, at last.</p>{FILLER}', encoding='utf-8')
    (notes / 'template.json').write_text(json.dumps({'name': 'Notes', 'version': 1, 'pages': [
        {'id': 'demo', 'title': 'Demo notes', 'file': 'demo.html'}]}), encoding='utf-8')


def box(page):
    return page.locator('am-search input')


def results(page):
    return page.locator('am-search a')


def in_view(page, locator):
    """Wait until the element is on screen, away from the top of the page."""
    expect(locator).to_be_in_viewport()
    page.wait_for_function('scrollY > 200')


def check_every_page(page, base):
    """The shortcut works everywhere, adds nothing until used, and Escape leaves the page as it was."""
    for path in ('/', SAMPLE, PLAN, '/history.html?doc=sample', '/pages/artifact-template-1/sample.html',
                 '/pages/pr-review/self.html', '/pages/github-diff/local.html', '/pages/notes/demo.html'):
        page.goto(base + path)
        expect(page.locator('am-search')).to_have_count(0)
        page.keyboard.press(SHORTCUT)
        expect(box(page)).to_be_focused()
        expect(results(page).first).to_have_class('on')
        box(page).fill('narwhal')
        expect(results(page)).to_have_count(1)
        expect(results(page)).to_contain_text('A narwhal, at last.')
        expect(results(page).locator('.line b')).to_have_text('narwhal')
        page.keyboard.press('Escape')
        expect(page.locator('am-search')).to_be_hidden()
        assert page.url == base + path, page.url


def check_landing(page, base):
    """Opening a result scrolls to the text it matched, on static pages and on ones a script draws."""
    def search(words):
        page.goto(base + '/')
        page.keyboard.press(SHORTCUT)
        box(page).fill(words)
        expect(results(page)).to_have_count(1)
        page.keyboard.press('Enter')

    search('narwhal')
    page.wait_for_url('**/pages/notes/demo.html*')
    in_view(page, page.get_by_text('A narwhal, at last.'))
    # The heading itself, not its entry in the sidebar's "On this page".
    search('quokka migration')
    page.wait_for_url('**' + PLAN + '*')
    in_view(page, page.locator('#content h2', has_text='Quokka migration'))
    # On the page that is open already.
    page.evaluate('scrollTo({top: 0, behavior: "instant"})')
    page.keyboard.press(SHORTCUT)
    box(page).fill('quokkas')
    expect(results(page)).to_have_count(1)
    expect(results(page).locator('.line')).to_have_text('Move the 🎉 quokkas twice <i>.')
    expect(results(page).locator('.line b')).to_have_text('quokkas')
    results(page).click()
    expect(page.locator('am-search')).to_be_hidden()
    in_view(page, page.locator('#content b', has_text='twice'))
    page.set_viewport_size({'width': 1280, 'height': 400})
    search('empty result')
    page.wait_for_url('**/pages/pr-review/self.html*')
    expect(page.locator('#item-c2')).to_be_in_viewport()
    page.set_viewport_size({'width': 1280, 'height': 800})


def check_keys(page, base):
    page.goto(base + SAMPLE)
    page.keyboard.press(SHORTCUT)
    expect(page.locator('am-search .count')).to_have_text('Recently changed')
    # The user's own pages, then the live diff, then the samples.
    expect(results(page).locator('.title')).to_contain_text(['Local changes'])
    assert set(results(page).locator('.title').all_inner_texts()[:2]) == {'Demo notes', 'Rollout plan'}
    page.keyboard.press('ArrowUp')
    expect(results(page).last).to_have_class('on')
    page.keyboard.press('ArrowDown')
    page.keyboard.press('ArrowDown')
    expect(results(page).nth(1)).to_have_class('on')
    assert box(page).get_attribute('aria-activedescendant') == results(page).nth(1).get_attribute('id')
    page.keyboard.press('Tab')
    expect(box(page)).to_be_focused()
    page.keyboard.type('zzz')
    expect(page.locator('am-search .note')).to_have_text('No artifacts match')
    expect(box(page)).to_have_value('zzz')
    page.keyboard.press('Enter')  # nothing to open
    expect(box(page)).to_be_visible()
    # Enter right after typing opens the result for what was typed, not the one shown before it.
    page.keyboard.press(SHORTCUT)  # selects the text, ready to replace
    page.keyboard.insert_text('rollout')
    page.keyboard.press('Enter')
    page.wait_for_url('**' + PLAN + '*')
    # A new tab leaves this page and its search as they are.
    page.keyboard.press(SHORTCUT)
    box(page).fill('narwhal')
    expect(results(page)).to_have_count(1)
    with page.context.expect_page() as opened:
        page.keyboard.press('Control+Enter')
    opened.value.wait_for_url('**/pages/notes/demo.html*')
    opened.value.close()
    expect(box(page)).to_have_value('narwhal')
    # Outside the box closes it.
    page.mouse.click(5, 5)
    expect(page.locator('am-search')).to_be_hidden()


def check_draft(page, base):
    """Opening the search keeps an unsent comment, and closing it returns to the comment."""
    page.goto(base + PLAN)
    draft = page.locator('#c-page-text')
    draft.fill('Not sent yet')
    page.keyboard.press(SHORTCUT)
    box(page).fill('narwhal')
    page.keyboard.press('Escape')
    expect(draft).to_be_focused()
    expect(draft).to_have_value('Not sent yet')


def check_buttons(page, base):
    page.goto(base + '/')
    page.get_by_role('button', name='Search all artifacts').click()
    expect(box(page)).to_be_focused()
    page.keyboard.press('Escape')
    page.locator('.kind', has_text='Confluence doc').click()
    expect(page.get_by_role('heading', name='Confluence doc')).to_be_visible()
    for path in ('/pages/pr-review/self.html', '/pages/github-diff/local.html'):
        page.goto(base + path)
        nav = page.locator('am-template-nav')
        nav.locator('.open-btn').click()
        nav.get_by_role('button', name='Search all artifacts').click()
        expect(box(page)).to_be_focused()
        expect(nav.locator('aside')).not_to_be_visible()
        page.keyboard.press('Escape')
        # Escape with a page list open under the search closes only the search.
        nav.locator('.open-btn').click()
        page.keyboard.press(SHORTCUT)
        page.keyboard.press('Escape')
        expect(page.locator('am-search')).to_be_hidden()
        expect(nav.locator('aside')).to_be_visible()


def check_theme_and_failure(page, base):
    page.goto(base + SAMPLE)
    page.locator('#theme-btn').click()
    page.keyboard.press(SHORTCUT)
    expect(page.locator('am-search')).to_have_class('dark')
    page.route('**/api/search*', lambda route: route.abort())
    box(page).fill('narwhal')
    expect(page.locator('am-search .note')).to_contain_text("Couldn't search")
    page.unroute('**/api/search*')
    page.keyboard.press('Enter')  # tries again
    page.wait_for_url('**/pages/notes/demo.html*')


CHECKS = (check_every_page, check_landing, check_keys, check_draft, check_buttons, check_theme_and_failure)


def main():
    checks = [check for check in CHECKS if check.__name__ in sys.argv[1:] or not sys.argv[1:]]
    with tempfile.TemporaryDirectory() as workspace:
        root = Path(workspace)
        write_pages(root)
        server = make_server(0, Catalog(root / 'templates'), Comments(root / 'comments.sqlite3'), repo=ROOT)
        server.RequestHandlerClass.log_message = lambda *args: None
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_PATH') or None)
                try:
                    for check in checks:
                        context = browser.new_context(viewport={'width': 1280, 'height': 800}, color_scheme='light')
                        page = context.new_page()
                        errors = []
                        page.on('pageerror', lambda e: errors.append(str(e)))
                        check(page, base)
                        assert not errors, (check.__name__, errors)
                        context.close()
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()
    print('Search page checks passed.')


if __name__ == '__main__':
    main()
