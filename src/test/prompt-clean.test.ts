import { describe, expect, it } from "vitest";
import { emptySections, toCleanPromptText, slugifyFilename } from "@/lib/prompt-types";

describe("toCleanPromptText", () => {
  it("omits empty sections and (empty) placeholders", () => {
    const sections = {
      ...emptySections(),
      role: "You are a frontend engineer",
      instructions: "Ship accessible dark mode",
      examples: "(empty)",
    };
    const text = toCleanPromptText(sections);
    expect(text).toContain("## Role");
    expect(text).toContain("You are a frontend engineer");
    expect(text).toContain("## Instructions");
    expect(text).not.toContain("## Examples");
    expect(text).not.toContain("(empty)");
    expect(text).not.toContain("Lock");
  });

  it("falls back to built_prompt when sections missing", () => {
    const built = "## Role\nEngineer\n\n## Context\n(empty)\n\n## Instructions\nDo the thing";
    expect(toCleanPromptText(null, built)).toBe(
      "## Role\nEngineer\n\n## Instructions\nDo the thing",
    );
  });
});

describe("slugifyFilename", () => {
  it("produces a safe basename", () => {
    expect(slugifyFilename("Dark Mode!! Toggle")).toBe("dark-mode-toggle");
    expect(slugifyFilename("   ")).toBe("prompt");
  });
});
