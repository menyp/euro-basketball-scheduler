'use strict';

/**
 * lint-page.js — lints the JavaScript inside ../index.html.
 *
 * Run: node lint-page.js   (from tests/ after npm install)
 *
 * The page is one HTML file, so its inline <script> blocks are cut out and
 * linted one by one. Reported line numbers are index.html line numbers.
 * Only rules that catch real mistakes and pass today are switched on, so CI
 * can block on them: undefined names, duplicate object keys, unreachable code.
 */

const fs = require('fs');
const path = require('path');
const { Linter } = require('eslint');
const globals = require('globals');

const htmlPath = path.resolve(__dirname, '..', 'index.html');
const html = fs.readFileSync(htmlPath, 'utf8');

const config = [{
  languageOptions: {
    ecmaVersion: 'latest',
    sourceType: 'script',
    globals: Object.assign({}, globals.browser, { XLSX: 'readonly' })
  },
  rules: {
    'no-undef': 'error',
    'no-dupe-keys': 'error',
    'no-unreachable': 'error'
  }
}];

const linter = new Linter({ configType: 'flat' });
const scriptRe = /<script(?![^>]*\bsrc\s*=)[^>]*>([\s\S]*?)<\/script>/gi;
let match, blocks = 0, problems = 0;

while ((match = scriptRe.exec(html)) !== null) {
  blocks++;
  const code = match[1];
  const bodyStart = match.index + match[0].indexOf('>') + 1;
  const lineOffset = html.slice(0, bodyStart).split('\n').length - 1;
  linter.verify(code, config, { filename: 'index-inline-script.js' }).forEach(function(m) {
    problems++;
    console.log('index.html:' + (m.line + lineOffset) + ':' + m.column + '  ' + (m.ruleId || 'parse') + '  ' + m.message);
  });
}

console.log('Page lint: ' + blocks + ' script block(s), ' + problems + ' problem(s)');
process.exit(problems > 0 ? 1 : 0);
