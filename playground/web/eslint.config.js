// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import js from '@eslint/js';
import tseslint from 'typescript-eslint';
import reactHooks from 'eslint-plugin-react-hooks';

export default tseslint.config(
  { ignores: ['dist', 'node_modules'] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    plugins: { 'react-hooks': reactHooks },
    rules: {
      ...reactHooks.configs.recommended.rules,
      '@typescript-eslint/no-explicit-any': 'off',
      '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_', varsIgnorePattern: '^_' }],
    },
  },
  {
    // ui/ components take variants, never className/style overrides (theme rule 2).
    files: ['src/ui/**/*.tsx'],
    rules: {
      'no-restricted-syntax': ['error', {
        selector: "TSPropertySignature[key.name=/^(className|style)$/]",
        message: 'ui/ components accept no className/style; add a variant instead.',
      }],
    },
  },
);
