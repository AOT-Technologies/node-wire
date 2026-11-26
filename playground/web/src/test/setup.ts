// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import '@testing-library/jest-dom/vitest';

// jsdom lacks these; Radix and React Flow touch them.
class RO { observe() {} unobserve() {} disconnect() {} }
(globalThis as any).ResizeObserver ??= RO;
if (!(HTMLElement.prototype as any).hasPointerCapture) {
  (HTMLElement.prototype as any).hasPointerCapture = () => false;
  (HTMLElement.prototype as any).releasePointerCapture = () => {};
  (HTMLElement.prototype as any).scrollIntoView = () => {};
}
if (!(HTMLDialogElement.prototype as any).showModal) {
  (HTMLDialogElement.prototype as any).showModal = function () { this.open = true; };
  (HTMLDialogElement.prototype as any).close = function () { this.open = false; this.dispatchEvent(new Event('close')); };
}
window.matchMedia ??= ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, onchange: null, addListener() {}, removeListener() {}, dispatchEvent: () => false })) as any;
// TanStack Router's scroll restoration calls scrollTo; axe probes canvas for icon ligatures.
window.scrollTo = (() => {}) as typeof window.scrollTo;
HTMLCanvasElement.prototype.getContext = (() => null) as any;
