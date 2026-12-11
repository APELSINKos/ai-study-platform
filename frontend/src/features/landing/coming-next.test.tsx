import { screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Locale } from "@/i18n/config";
import { stubIntersectionObserver } from "@/test/intersection-observer";
import { renderWithIntl } from "@/test/render";

import { ClosingCta } from "./closing-cta";
import { Hero } from "./hero/hero";
import { Practice } from "./practice/practice";
import { RememberLonger } from "./remember/remember-longer";

describe("the landing page's account of what Recall does", () => {
  beforeEach(() => {
    stubIntersectionObserver();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it.each([
    ["Practise until it sticks", "en", "Coming next"],
    ["Remember it longer", "en", "Coming next"],
    ["Тренируйтесь, пока не запомнится", "ru", "Скоро"],
    ["Помните дольше", "ru", "Скоро"],
  ] as const)("marks the section “%s” as coming next (%s)", (title, locale: Locale, label) => {
    renderWithIntl(
      <>
        <Practice />
        <RememberLonger />
      </>,
      { locale },
    );

    const section = screen.getByRole("region", { name: title });
    const note = within(section).getByText(label);
    // Right under the section's title, before anything it says about the feature.
    expect(within(section).getByRole("heading", { level: 2 }).nextElementSibling).toBe(note);
  });

  it("speaks of quizzes as live and flashcards and spaced reviews as coming next", () => {
    renderWithIntl(
      <>
        <Practice />
        <RememberLonger />
      </>,
    );

    expect(screen.getByText(/Recall already writes multiple-choice quizzes/)).toBeInTheDocument();
    expect(
      screen.getByText(/Flashcards and spaced repetition are coming next/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Recall will schedule each card/)).toBeInTheDocument();
    expect(screen.getByText(/Quiz results already show/)).toBeInTheDocument();
  });

  it("tells what works today and what comes next from the first screen", () => {
    renderWithIntl(<Hero />);

    const lead = screen.getByText(/cuts each file into searchable passages/);
    expect(lead).toHaveTextContent(
      "answers your questions with links to the source passages and generates quizzes from your notes. Flashcards are coming next.",
    );
    expect(lead).not.toHaveTextContent(/Quizzes and flashcards are coming next/i);
  });

  it("invites a first upload, search, cited questions and quiz generation", () => {
    renderWithIntl(<ClosingCta />);

    expect(
      screen.getByText(
        "Create an account, upload the chapter you are studying now, see its summary, topics and study time, search its passages, ask questions with cited sources and generate a quiz.",
      ),
    ).toBeInTheDocument();
  });
});
