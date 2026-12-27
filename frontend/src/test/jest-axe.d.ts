import "vitest";

// @types/jest-axe augments jest's matchers only; vitest's `Assertion` needs its own.
declare module "vitest" {
  interface Assertion {
    toHaveNoViolations(): void;
  }
  interface AsymmetricMatchersContaining {
    toHaveNoViolations(): void;
  }
}
