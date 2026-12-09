// Stateless, line-local highlighting: diff hunks need not contain whole files.
(() => {
  'use strict';
  const byExtension = new Map();
  const block = /\/\*[\s\S]*?(?:\*\/|$)/;
  const slash = /\/\/[^\r\n]*/;
  const hash = /#[^\r\n]*/;
  const quoted = /"(?:\\[\s\S]|[^"\\])*"?|'(?:\\[\s\S]|[^'\\])*'?/;
  const template = /`(?:\\[\s\S]|[^`\\])*`?/;
  const number = /\b(?:0[xX][\da-fA-F_]+|0[bB][01_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?)/;
  const word = /[A-Za-z_$][\w$]*/;
  const constants = new Set('true false null nil undefined None True False'.split(' '));

  function language(extensions, keywords, comments, options = {}) {
    const rules = {
      comment: comments,
      string: options.strings || [quoted],
      tag: options.tag ? [options.tag] : [],
      number: [number],
      word: [word],
    };
    const alternatives = Object.entries(rules).filter(([, patterns]) => patterns.length)
      .map(([kind, patterns]) => `(?<${kind}>${patterns.map(p => p.source).join('|')})`);
    const lexer = {tokens: new RegExp(alternatives.join('|'), 'g'), keywords: new Set(keywords.split(' ')), ...options};
    for (const ext of extensions.split(' ')) byExtension.set(ext, lexer);
  }

  language('js jsx mjs cjs ts tsx mts cts', 'as async await break case catch class const constructor continue default delete do else enum export extends finally for from function if implements import in instanceof interface let new of private public readonly return static super switch this throw try type typeof var void while yield', [slash, block], {strings: [quoted, template]});
  language('py pyi', 'and as assert async await break case class continue def del elif else except finally for from global if import in is lambda match nonlocal not or pass raise return try while with yield', [hash]);
  language('c h cc cpp cxx hpp cs java kt go rs swift', 'abstract auto bool boolean break byte case catch char class const continue crate default defer do double else enum extends extern final float fn for func go if impl implements import int interface let long match mod mut namespace new package private protected pub public return self static string struct switch this throw trait try type typedef uint unsigned use using var virtual void while', [slash, block]);
  language('sh bash zsh', 'case do done elif else esac export fi for function if in local return then until while', [hash]);
  language('rb', 'begin case class def do else elsif end ensure for if in module next require rescue return self unless until when while yield', [hash]);
  language('json', '', [], {data: true, strings: [/"(?:\\[\s\S]|[^"\\])*"?/]});
  language('yaml yml toml', '', [hash], {data: true});
  language('html htm xml svg', '', [/<!--[\s\S]*?(?:-->|$)/], {data: true, tag: /<\/?[\w:-]+/});
  language('css scss', '', [block], {data: true, tag: /@[\w-]+/});

  window.diffSyntax = function diffSyntax(node, line, path) {
    line = String(line ?? '');
    const ext = /\.([a-z0-9]+)$/i.exec(path || '');
    const lexer = ext && byExtension.get(ext[1].toLowerCase());
    // Bound work and DOM size for minified source lines.
    if (!lexer || line.length > 8192) {
      node.textContent = line;
      return;
    }
    const doc = node.ownerDocument;
    const fragment = doc.createDocumentFragment();
    const tokens = lexer.tokens;
    // The +/- marker is drawn by CSS, so the line is source text only.
    tokens.lastIndex = 0;
    let end = 0, match;
    while ((match = tokens.exec(line))) {
      const text = match[0];
      let kind = Object.keys(match.groups).find(key => match.groups[key] !== undefined);
      if (kind === 'word') {
        if (lexer.keywords.has(text)) kind = 'keyword';
        else if (constants.has(text)) kind = 'constant';
        else if (!lexer.data && /^\s*\(/.test(line.slice(tokens.lastIndex))) kind = 'function';
        else continue;
      }
      if (end < match.index) fragment.append(line.slice(end, match.index));
      const span = doc.createElement('span');
      span.className = 'diff-syntax-' + kind;
      span.textContent = text;
      fragment.append(span);
      end = tokens.lastIndex;
    }
    if (end < line.length) fragment.append(line.slice(end));
    node.replaceChildren(fragment);
  };
})();
