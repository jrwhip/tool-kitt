---
stack: angular
title: Angular
apply_to: "**/*.ts,**/*.html,**/*.scss"
---

## Angular

Applies to Angular source: `*.ts`, `*.html` and `*.scss` files. Modern
Angular (v20 and later) is the standard here. Code that follows older
patterns is a finding even when it works. Where the project's own
`AGENTS.md` or `CLAUDE.md` is more specific, the project wins.

Severity: **Important** marks code that is wrong or breaks a
non-negotiable rule. **Nit** marks a convention miss. Report the rule's
severity unless the context clearly changes it.

### Reactive data flow (signals and RxJS)

- Important: `subscribe()` used to pull a value out of an Observable and
  store it in a signal or field. Use `toSignal()`, `rxResource`,
  `httpResource` or the `async` pipe.
- Important: `effect()` used to propagate state (writing one signal from
  another). `effect()` is only for syncing to something outside Angular
  (DOM APIs, analytics, logging). Derived state is `computed()`;
  dependent writable state is `linkedSignal()`.
- Important: a value converted from signal to Observable and back again
  (or the reverse) in the same flow. Convert once, at one boundary.
- Important: `tap()` that mutates state. `tap()` is for logging and
  debugging only.
- Important: imperative loading or saving flags (`isLoading`, `isSaving`
  set by hand around a call). Use `rxResource`/`httpResource` status, or
  the right flattening operator: `exhaustMap` prevents a double submit,
  `switchMap` cancels stale requests, `concatMap` keeps order.
- Nit: a transformation done before wrapping a value in `of()` instead of
  inside the pipeline.

### Components

- Important: a component without `changeDetection:
  ChangeDetectionStrategy.OnPush`.
- Important: `@Input()` / `@Output()` decorators in new or changed code.
  Use the `input()`, `input.required()`, `output()` and `model()`
  functions.
- Important: constructor injection in new or changed code. Use
  `inject()`.
- Important: structural directives `*ngIf`, `*ngFor`, `*ngSwitch`. Use the
  built-in `@if`, `@for` (with `track`) and `@switch` blocks.
- Important: a new NgModule outside legacy code.
- Nit: `standalone: true` set explicitly (the default since v20).
- Nit: `ngClass` or `ngStyle`. Use `[class.x]` / `[style.x]` bindings.
- Nit: `@HostBinding` or `@HostListener`. Use the `host` object in the
  decorator.
- Nit: a static `<img>` without `NgOptimizedImage` (`ngSrc`). Inline
  base64 images are exempt.

### TypeScript

- Important: `any`, explicit or implied. Use a real type, or `unknown`
  and narrow it.
- Important: a `for`, `for...of`, `for...in` or `while` loop used to
  iterate a collection. The house rule is functional methods: `map()`,
  `filter()`, `reduce()`, `forEach()`, with nested `forEach` where an
  algorithm needs nested iteration.

### Accessibility

- Important: an interactive element that cannot be reached or operated
  by keyboard, a form control with no label, or an image with no `alt`.
- Important: a change that would fail an AXE check or WCAG AA (contrast,
  missing ARIA on a custom widget, focus lost after a dialog or route
  change).

### Workspace conventions

- Important: a hand-written `HttpClient` call for an endpoint that has a
  generated API service, or a hand edit to a generated client file.
- Nit: Angular CLI commands in scripts or docs of an Nx workspace. Use
  the workspace's Nx runner (`npx nx`, `pnpm nx`).

### Verification the change should show

- The app builds and its tests pass (`ng build` / `ng test`, or the Nx
  equivalents). A change that adds behaviour without a test is a Nit
  unless the project's instructions make tests mandatory.

Deep review is done by the kitt Angular pack's perfectionist reviewer
agent (`kitt-angular-perfectionist-reviewer`), which reads the full
reference set. These rules are the checkable subset for automated code
review.
