import type { ReactNode } from "react";
import { Link } from "react-router";
import { DISCLAIMER } from "../public";
import { Mark } from "./Layout";

/** The public pages' frame: a slim header and a footer that always carries the disclaimer. No
 * staff rail, no sign-in needed. */
export default function PublicShell({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-screen flex-col">
      <header className="border-b bg-sheet">
        <div className="mx-auto flex max-w-3xl items-center justify-between gap-4 px-5 py-3">
          <Link to="/verify" className="flex items-center gap-3">
            <Mark className="size-8 text-stamp" />
            <span className="leading-tight">
              <span className="block font-extrabold tracking-[0.04em]">WASP</span>
              <span className="block text-xs text-muted">Check an approval</span>
            </span>
          </Link>
          <Link to="/login" className="text-sm font-medium text-link underline underline-offset-2 hover:text-ink-hover">
            Staff sign in
          </Link>
        </div>
      </header>
      <main className="mx-auto w-full max-w-3xl flex-1 px-5 py-8 text-[1.0625rem] sm:py-12">{children}</main>
      <footer className="border-t bg-sheet">
        <p className="mx-auto max-w-3xl px-5 py-4 text-sm text-muted" role="note">
          {DISCLAIMER}
        </p>
      </footer>
    </div>
  );
}
