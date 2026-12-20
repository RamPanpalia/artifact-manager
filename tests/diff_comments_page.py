"""Browser test for GitHub-style line comments on the GitHub diff template.

A reviewer comments on a line; the agent answers through the same comment API that
`artifact-manager comment reply` uses, and the page shows the reply without reloading.

Run: python tests/diff_comments_page.py (optionally set PLAYWRIGHT_CHROMIUM_PATH).
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from artifact_manager.catalog import Catalog
from artifact_manager.server import make_server
from artifact_manager.comments.storage import Comments

DOC = 'github-diff--local'


def main():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        repo = root / 'repo'
        subprocess.run(['git', 'init', '-q', str(repo)], check=True)
        source = repo / 'app.py'
        source.write_text(''.join(f'def f{n}():\n    return {n}\n\n' for n in range(30)), encoding='utf8')
        subprocess.run(['git', 'add', '.'], cwd=repo, check=True)
        subprocess.run(['git', '-c', 'user.name=Fixture', '-c', 'user.email=test@localhost', '-c', 'commit.gpgsign=false',
                        'commit', '-qm', 'base'], cwd=repo, check=True)
        # Line 38 changes; new line 38 is "retry = 3".
        source.write_text(source.read_text().replace('    return 12\n', '    retry = 3\n    return 12 * retry\n'),
                          encoding='utf8')
        with make_server(0, Catalog(root / 'templates'), Comments(root / 'store.sqlite3'), repo) as server:
            server.RequestHandlerClass.log_message = lambda *args: None
            threading.Thread(target=server.serve_forever, daemon=True).start()
            base = f'http://127.0.0.1:{server.server_port}'

            def api(path, method='GET', data=None):
                body = None if data is None else json.dumps(data).encode()
                request = Request(base + path, data=body, method=method, headers={'Content-Type': 'application/json'})
                with urlopen(request) as response:
                    return json.load(response)

            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_PATH') or None)
                    context = browser.new_context(viewport={'width': 1280, 'height': 900})
                    context.add_init_script("localStorage.setItem('cf-author', 'Reviewer')")
                    page = context.new_page()
                    errors = []
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    page.goto(base + '/pages/github-diff/local.html')
                    card = page.locator('.card').filter(has=page.locator('summary .name', has_text='app.py'))
                    expect(card.locator('.comment-count')).to_be_hidden()

                    # The blue + on a hovered line opens GitHub's Write / Preview form under it.
                    line = card.locator('td.src[data-key="R38"]')
                    line.hover()
                    line.get_by_role('button', name='Add a comment to this line (app.py line 38)').click()
                    form = card.locator('tr.new-comment-row')
                    form.locator('textarea').fill('Should `retry` come from **settings**?')
                    expect(form.locator('.composer-head strong')).to_have_text('Add a comment on line R38')
                    expect(form.get_by_role('button', name='Start a review')).to_have_count(0)
                    form.get_by_role('tab', name='Preview').click()
                    expect(form.locator('textarea')).to_be_hidden()
                    expect(form.get_by_role('tab', name='Preview')).to_have_attribute('aria-selected', 'true')
                    expect(form.locator('.md-preview strong')).to_have_text('settings')
                    form.get_by_role('button', name='Comment', exact=True).click()
                    thread = card.locator('tr.thread-row')
                    expect(thread.locator('.rc-body code')).to_have_text('retry')
                    stored, = api('/api/comments?doc=' + DOC)
                    assert (stored['item'], stored['author']) == ('app.py:R38', 'Reviewer'), stored
                    expect(card.locator('.comment-count')).to_have_text('1')

                    # The agent picks it up and replies; the page shows it without a reload.
                    api('/api/leases', 'POST', {'group': 'GitHub diff', 'session': 'agent', 'agent_author': 'Codex'})
                    expect(thread.locator('.working')).to_contain_text('Codex is replying', timeout=8000)
                    expect(thread.locator('.working .avatar img')).to_have_attribute('src', '/codex.svg')
                    api(f"/api/comments/{stored['id']}/replies", 'POST',
                        {'body': 'Done: it reads `settings.RETRY_COUNT` now.', 'author': 'Codex', 'agent': True})
                    expect(thread.locator('.review-comment')).to_have_count(2, timeout=8000)
                    expect(thread.locator('.review-comment').nth(1).locator('.Label')).to_have_text('bot')
                    logo = thread.locator('.review-comment').nth(1).locator('.avatar img')
                    expect(logo).to_have_attribute('src', '/codex.svg')
                    logo.evaluate('(img) => img.decode()')
                    expect(thread.locator('.working')).to_have_count(0)

                    # Open conversations can fold without resolving or discarding a draft.
                    thread.get_by_role('button', name='Reply...').click()
                    thread.locator('textarea').fill('Draft before collapse')
                    thread.get_by_role('button', name='Hide conversation', exact=True).click()
                    expect(thread.locator('.review-comment')).to_have_count(0)
                    expect(card.locator('.comment-count')).to_have_text('1')
                    thread.get_by_role('button', name='Show conversation', exact=True).click()
                    expect(thread.locator('textarea')).to_have_value('Draft before collapse')

                    # The reviewer replies in the thread, then resolves it.
                    thread.locator('textarea').fill('Thanks!')
                    thread.get_by_role('button', name='Comment', exact=True).click()
                    expect(thread.locator('.review-comment')).to_have_count(3)
                    thread.get_by_role('button', name='Resolve conversation').click()
                    expect(thread.locator('.rt-head')).to_contain_text('Resolved')
                    expect(thread.locator('.review-comment')).to_have_count(0)
                    expect(card.locator('.comment-count')).to_be_hidden()
                    thread.get_by_role('button', name='Show resolved conversation').click()
                    thread.get_by_role('button', name='Unresolve conversation').click()
                    expect(thread.locator('.rt-head')).to_have_count(0)

                    # A removed line takes an "L" key; split view shows the thread under its line too.
                    removed = card.locator('td.src[data-key="L38"]')
                    removed.hover()
                    removed.locator('.add-line-comment').click()
                    card.locator('tr.new-comment-row textarea').fill('Was 12 intended here?')
                    card.locator('tr.new-comment-row').get_by_role('button', name='Comment', exact=True).click()
                    expect(card.locator('tr.thread-row')).to_have_count(2)
                    assert sorted(t['item'] for t in api('/api/comments?doc=' + DOC)) == ['app.py:L38', 'app.py:R38']
                    page.get_by_role('button', name='Split', exact=True).click()
                    expect(card.locator('tr.thread-row')).to_have_count(2)

                    page.get_by_role('button', name='Unified', exact=True).click()

                    # Several lines: drag the + from new line 38 to new line 39, as on GitHub.
                    start, end = card.locator('td.src[data-key="R38"]'), card.locator('td.src[data-key="R39"]')
                    end.scroll_into_view_if_needed()
                    page.mouse.wheel(0, 300)   # keep both ends on screen; threads sit between them
                    start.hover()
                    plus = start.locator('.add-line-comment').bounding_box()
                    target = end.bounding_box()
                    page.mouse.move(plus['x'] + 11, plus['y'] + 11)
                    page.mouse.down()
                    page.mouse.move(target['x'] + 40, target['y'] + target['height'] / 2, steps=5)
                    expect(card.locator('td.src.selected-line')).to_have_count(2)
                    page.mouse.up()
                    form = card.locator('tr.new-comment-row')
                    expect(form.locator('.composer-head strong')).to_have_text('Add a comment on lines R38 to R39')
                    form.locator('textarea').fill('### Retry\n\n| Setting | Default |\n|---|---:|\n| `RETRY_COUNT` | 3 |\n\n'
                                                  '- [x] add the setting\n- [ ] ~~skip~~ test it\n\n'
                                                  '```suggestion\n    retry = settings.RETRY_COUNT\n    return 12 * retry\n```')
                    form.get_by_role('button', name='Comment', exact=True).click()
                    ranged = card.locator('tr.thread-row', has=page.locator('.rt-lines'))
                    expect(ranged.locator('.rt-lines')).to_have_text('Comment on lines R38 to R39')
                    expect(card.locator('td.src.selected-line')).to_have_count(0)
                    assert any(t['item'] == 'app.py:R38-R39' for t in api('/api/comments?doc=' + DOC))
                    # GitHub-flavoured markdown: heading, table with its header, task list, strikethrough, suggestion.
                    body = ranged.locator('.rc-body')
                    expect(body.locator('h3')).to_have_text('Retry')
                    expect(body.locator('table th')).to_have_text(['Setting', 'Default'])
                    expect(body.locator('table td[align="right"]')).to_have_text('3')
                    expect(body.locator('input.task-list-item-checkbox:checked')).to_have_count(1)
                    expect(body.locator('del')).to_have_text('skip')
                    suggestion = body.locator('.suggested-change')
                    expect(suggestion.locator('.sg-head')).to_have_text('Suggested change')
                    expect(suggestion.locator('tr.del')).to_have_count(2)   # the two commented lines
                    expect(suggestion.locator('tr.add')).to_have_count(2)
                    # Line numbers: click one, shift-click another.
                    card.locator('td.src[data-key="R37"]').locator('xpath=preceding-sibling::td[1]').click()
                    card.locator('td.src[data-key="R40"]').locator('xpath=preceding-sibling::td[1]').click(modifiers=['Shift'])
                    expect(card.locator('td.src.selected-line')).to_have_count(5)   # new 37, old 38, new 38-40
                    page.keyboard.press('Escape')
                    expect(card.locator('td.src.selected-line')).to_have_count(0)

                    # A thread on a line the diff doesn't show is listed above the file's diff.
                    api('/api/comments', 'POST', {'doc': DOC, 'body': 'Rename f1?', 'author': 'Reviewer', 'item': 'app.py:R4'})
                    expect(card.locator('.detached-threads')).to_contain_text('Line 4', timeout=8000)
                    expect(card.locator('.detached-threads .rc-body')).to_have_text('Rename f1?')

                    # An entire file can be discussed without selecting a code line.
                    card.get_by_role('button', name='Add a file comment').click()
                    file_form = card.locator('.file-comment-form')
                    expect(file_form.locator('textarea')).to_be_focused()
                    file_form.locator('textarea').fill('Can we cover the whole module in an integration test?')
                    file_form.get_by_role('button', name='Comment', exact=True).click()
                    file_thread = card.locator('.file-threads .thread-wrap')
                    expect(file_thread.locator('.rc-body')).to_contain_text('whole module')
                    file_comment = next(t for t in api('/api/comments?doc=' + DOC) if t['item'] == 'app.py:file')
                    file_thread.get_by_role('button', name='Hide conversation', exact=True).click()
                    expect(file_thread.locator('.rc-body')).to_have_count(0)
                    page.get_by_role('button', name='Split', exact=True).click()
                    file_thread.get_by_role('button', name='Show conversation', exact=True).click()
                    api(f"/api/comments/{file_comment['id']}/replies", 'POST',
                        {'body': 'I will add that test.', 'author': 'Codex', 'agent': True})
                    expect(file_thread.locator('.rc-body').last).to_have_text('I will add that test.', timeout=8000)

                    assert not errors, errors
                    browser.close()
            finally:
                server.shutdown()
    print('Diff comment checks passed.')


if __name__ == '__main__':
    main()
