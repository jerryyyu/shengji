// @vitest-environment node
import { describe, expect, it } from "vitest";
import { card, DiagramError } from "./cards";
import { inline } from "./markdown";
import { QUIZ_JS, cardDefs, renderQuiz } from "./interactive";

describe("the card faces", () => {
  it("draws each face the page points at once, as the card diagrams draw it, and no other", () => {
    const defs = cardDefs('<use href="#gic-S10"/><use href="#gic-S10"/><use href="#gic-BJ"/>');
    expect(defs).toContain(`<defs><g id="gic-BJ">${card("BJ", 0, 0)}</g><g id="gic-S10">${card("S10", 0, 0)}</g></defs>`);
  });
});

describe("the quiz", () => {
  const QUIZ = { ask: "Which?", names: "West", plays: "SQ SQ", hand: "SK SJ S3 S3", options: "SJ SK | S3 S3",
    answer: "2", why: "You owe the pair." };

  it("shows the options and a closed answer anyone can open", () => {
    const html = renderQuiz(QUIZ, "en", inline);
    expect(html).toContain('<li data-opt="n"><strong>A.</strong>');
    expect(html).toContain('<li data-opt="y"><strong>B.</strong>');
    expect(html).toMatch(/<details class="gi-ans"><summary>Answer<\/summary><p><strong>B\.<\/strong> You owe the pair\.<\/p><\/details>/);
  });

  it("refuses an answer that is not an option", () => {
    expect(() => renderQuiz({ ...QUIZ, answer: "3" }, "en", inline)).toThrow(DiagramError);
    expect(() => renderQuiz({ ...QUIZ, why: "" }, "en", inline)).toThrow(DiagramError);
  });
});

describe("the page script", () => {
  it("parses, and writes text and elements only, never markup", () => {
    expect(() => new Function(QUIZ_JS)).not.toThrow();
    expect(QUIZ_JS).not.toMatch(/innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(/);
  });
});
