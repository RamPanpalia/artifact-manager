"""Browser test for what every template gets by default.

- A template without its own page sidebar gets the top-left button and overlay page list.
- A page without its own comment panel gets the original comments-only panel, with comments on
  selected text, and otherwise looks exactly as it does on its own.

Run: python tests/template_defaults.py (optionally set PLAYWRIGHT_CHROMIUM_PATH).
"""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading

from PIL import Image, ImageChops
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from artifact_manager.catalog import Catalog
from artifact_manager.server import make_server
from artifact_manager.comments.storage import Comments

PANEL_W = 360
# A user-added template: its own styles and margins, and a page with no styles at all.
PAGES = {
    'v1-2': ('Release 1.2', '<!doctype html><html><head><meta charset="utf-8"><title>Release 1.2</title><style>'
             'body{font-family:Georgia,serif;margin:40px 60px;background:#fbf8f3}h1{color:#7a2e0e}'
             'table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:6px 10px}</style></head><body>'
             '<h1>Release 1.2</h1><p>Faster exports and a new sharing dialog.</p><ul><li>Exports finish twice as fast.</li>'
             '<li>Share with a whole team.</li></ul><h2>Changes</h2><table><tr><th>Area</th><th>Change</th></tr>'
             '<tr><td>Export</td><td>2x faster</td></tr></table><pre><code>share --team</code></pre><a href="#x">A link</a>'
             '</body></html>'),
    'v1-3': ('Release 1.3', '<!doctype html><html><head><meta charset="utf-8"><title>Release 1.3</title></head><body>'
             '<h1>Plain page</h1><p>No styles at all. <a href="#y">link</a></p><ol><li>One</li><li>Two</li></ol>'
             '<blockquote>Quote</blockquote><button>Native button</button><input placeholder="input"></body></html>'),
}


def png(data):
    return Image.open(io.BytesIO(data)).convert('RGB')


def check_navigation(browser, base):
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    page.goto(base + '/?page=confluence-doc/sample')
    expect(page.locator('#cf-side')).to_be_visible()
    expect(page.locator('am-template-nav')).to_have_count(0)  # the template has its own sidebar
    for key in ('artifact-template-1/sample', 'pr-review/self', 'pr-review/teammate', 'release-notes/v1-2'):
        page.goto(base + '/?page=' + key)
        button = page.locator('am-template-nav .open-btn')
        box = button.bounding_box()
        assert box['x'] < 20 and box['y'] < 20, (key, box)
        button.click()
        current = page.locator('am-template-nav a.on')
        expect(current).to_have_count(1)
        page.keyboard.press('Escape')
        expect(page.locator('am-template-nav aside')).not_to_be_visible()
    page.locator('am-template-nav .open-btn').click()
    links = page.locator('am-template-nav nav a')
    expect(links).to_have_text(['Release 1.2', 'Release 1.3'])
    expect(page.locator('am-template-nav .title')).to_have_text('Release notes')
    links.filter(has_text='Release 1.3').click()
    expect(page).to_have_url(base + '/pages/release-notes/v1-3.html')
    page.locator('am-template-nav .open-btn').click()
    page.locator('am-template-nav a', has_text='All templates').click()
    expect(page.locator('.kind b')).to_contain_text(['Release notes'])
    page.close()


def check_unchanged(browser, base, folder):
    """The page with the panel added looks exactly as on its own (at the width the open panel leaves)."""
    for scheme in ('light', 'dark'):
        for key in PAGES:
            reference = browser.new_page(viewport={'width': 1440 - PANEL_W, 'height': 700}, color_scheme=scheme)
            reference.goto((folder / (key + '.html')).as_uri())
            actual = browser.new_page(viewport={'width': 1440, 'height': 700}, color_scheme=scheme)
            actual.goto(f'{base}/pages/release-notes/{key}.html')
            expect(actual.locator('body')).to_have_class('panel-open')
            expect(actual.locator('#c-list')).to_contain_text('No open comments')
            for extra in ('am-template-nav', '#panel-btn'):
                actual.locator(extra).evaluate('e => e.style.visibility = "hidden"')
            shots = [png(reference.screenshot()), png(actual.screenshot(clip=dict(x=0, y=0, width=1440 - PANEL_W, height=700)))]
            box = ImageChops.difference(*shots).point(lambda v: 255 if v > 2 else 0).getbbox()
            assert box is None, f'{scheme} {key}: the page differs from its standalone rendering in {box}'
            reference.close()
            actual.close()


def check_comments(browser, base):
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    page.add_init_script("localStorage.setItem('cf-author', 'Reviewer')")
    page.goto(base + '/pages/release-notes/v1-2.html')
    page.get_by_text('Exports finish twice as fast.').dblclick(position={'x': 20, 'y': 10})
    page.locator('#ic-fab').click()
    expect(page.locator('#ic-quote')).to_have_text('Exports')
    page.locator('#ic-text').fill('Which export formats?')
    page.locator('#ic-save').click()
    expect(page.locator('.c-card')).to_contain_text('Which export formats?')
    page.reload()
    expect(page.locator('mark.ic-mark')).to_have_text('Exports')
    expect(page.locator('.c-card')).to_contain_text('Which export formats?')
    comments = json.loads(page.evaluate("fetch('/api/comments?doc=release-notes--v1-2').then(r => r.text())"))
    assert [c['quote'] for c in comments] == ['Exports'], comments
    page.close()


def check_codex_avatar(browser, base):
    page = browser.new_page()
    page.goto(base + '/pages/confluence-doc/sample.html')
    response = page.request.post(base + '/api/comments', data={'doc': 'sample', 'body': 'Review this'})
    assert response.ok, response.text()
    thread_id = response.json()['id']
    response = page.request.post(base + f'/api/comments/{thread_id}/replies',
                                 data={'author': 'Codex', 'agent': True, 'body': 'Reviewed'})
    assert response.ok, response.text()
    page.reload()
    reply = page.locator('.c-reply', has_text='Reviewed')
    expect(reply.locator('.c-who b')).to_have_text('Codex')
    logo = reply.locator('.cf-avatar[title="Codex"] img')
    expect(logo).to_have_attribute('src', '/codex.svg')
    logo.evaluate('(img) => img.decode()')
    page.close()


def check_reactions_show_on_hover(browser, base):
    """The emoji choices show only on the message under the pointer; reactions already given always show."""
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    page.goto(base + '/pages/confluence-doc/sample.html')
    thread = page.request.post(base + '/api/comments', data={'doc': 'sample', 'body': 'Hover over me'}).json()
    page.request.post(base + f'/api/comments/{thread["id"]}/replies', data={'author': 'You', 'body': 'A reply'})
    page.reload()
    page.add_style_tag(content='*{transition:none!important}')
    card = page.locator('.c-card', has_text='Hover over me')
    reply = card.locator('.c-reply')
    own, nested = card.locator(':scope > .c-actions .reaction-bar button'), reply.locator('.reaction-bar button')

    def check(buttons, shown):
        for index in range(4):
            expect(buttons.nth(index)).to_have_css('opacity', '1' if index in shown else '0')

    page.mouse.move(400, 500)
    check(own, []), check(nested, [])
    height = card.bounding_box()['height']
    card.locator('.c-body').first.hover()
    check(own, range(4)), check(nested, [])
    reply.locator('.c-body').hover()
    check(own, []), check(nested, range(4))
    assert card.bounding_box()['height'] == height  # nothing moves
    nested.nth(2).click()
    expect(nested.nth(2)).to_have_text('🎉 1')
    page.mouse.move(400, 500)
    check(own, []), check(nested, [2])
    # From the keyboard they show too.
    reply.get_by_role('button', name='Reply', exact=True).focus()
    page.keyboard.press('Tab')
    check(nested, range(4))
    # A touch screen has no hover, so they always show.
    touch = browser.new_context(viewport={'width': 1440, 'height': 900}, has_touch=True, is_mobile=True)
    phone = touch.new_page()
    phone.goto(base + '/pages/confluence-doc/sample.html')
    check(phone.locator('.c-card', has_text='Hover over me').locator('.c-reply .reaction-bar button'), range(4))
    touch.close()
    page.close()


def check_copied_confluence_editor_scroll(browser, base):
    page = browser.new_page(viewport={'width': 1280, 'height': 620})
    page.goto(base + '/pages/confluence-copy/demo.html')
    for i in range(8):
        response = page.request.post(base + '/api/comments',
                                     data={'doc': 'confluence-copy--demo', 'body': f'Review note {i}'})
        assert response.ok, response.text()
    page.reload()
    panel = page.locator('#c-panel')
    if not panel.is_visible():
        page.locator('#panel-btn').click()
    reply = panel.locator('.c-card', has_text='Review note 0')
    reply.get_by_role('button', name='Reply', exact=True).click()
    area = reply.locator('textarea')
    area.fill('A longer reply\n' * 35)
    area.press('End')
    area.press('x')
    expect(area).to_be_focused()
    page.wait_for_function('''() => {
        const area = document.activeElement;
        const composer = document.querySelector('.c-compose');
        return area.getBoundingClientRect().bottom <= composer.getBoundingClientRect().top + 1 &&
          area.scrollHeight - area.clientHeight - area.scrollTop <= 2;
    }''', timeout=3500)
    page.close()


def main():
    with tempfile.TemporaryDirectory() as workspace:
        root = Path(workspace)
        pack = root / 'templates' / 'release-notes'
        pack.mkdir(parents=True)
        (pack / 'template.json').write_text(json.dumps({'name': 'Release notes', 'version': 1, 'pages': [
            {'id': key, 'title': title, 'file': key + '.html'} for key, (title, _) in PAGES.items()]}))
        for key, (_, html) in PAGES.items():
            (pack / (key + '.html')).write_text(html, encoding='utf-8')
            (root / (key + '.html')).write_text(html, encoding='utf-8')
        confluence = root / 'templates' / 'confluence-copy'
        confluence.mkdir()
        (confluence / 'template.json').write_text(json.dumps({
            'name': 'Confluence copy', 'version': 1, 'sidebar': 'own',
            'pages': [{'id': 'demo', 'title': 'Demo', 'file': 'demo.html'}],
        }))
        source = ROOT / 'artifact_manager' / 'templates' / 'confluence-doc' / 'sample.html'
        (confluence / 'demo.html').write_bytes(source.read_bytes())
        server = make_server(0, Catalog(root / 'templates'), Comments(root / 'comments.sqlite3'))
        server.RequestHandlerClass.log_message = lambda *args: None
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_PATH') or None)
                try:
                    base = f'http://127.0.0.1:{server.server_port}'
                    check_copied_confluence_editor_scroll(browser, base)
                    check_codex_avatar(browser, base)
                    check_reactions_show_on_hover(browser, base)
                    check_navigation(browser, base)
                    check_unchanged(browser, base, root)
                    check_comments(browser, base)
                finally:
                    browser.close()
        finally:
            server.shutdown()
            worker.join()
    print('Template default checks passed.')


if __name__ == '__main__':
    main()
