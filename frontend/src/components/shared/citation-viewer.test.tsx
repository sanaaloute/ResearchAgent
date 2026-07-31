import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Citation } from "@/lib/api";
import {
  CitationList,
  CitationRef,
  citationSourceLabel,
} from "./citation-viewer";

const citation: Citation = {
  source_id: "doc-42",
  file: "security-whitepaper.md",
  excerpt: "All customer data is encrypted at rest with AES-256.",
  location: "Security > Encryption",
};

describe("citationSourceLabel", () => {
  it("prefers the file name when present", () => {
    expect(citationSourceLabel(citation)).toBe("security-whitepaper.md");
  });

  it("falls back to a web-source label for web-* ids", () => {
    expect(citationSourceLabel({ source_id: "web-3", excerpt: "x" })).toBe("Web source web-3");
  });

  it("falls back to the raw source id otherwise", () => {
    expect(citationSourceLabel({ source_id: "doc-7", excerpt: "x" })).toBe("doc-7");
  });
});

describe("CitationRef", () => {
  it("renders the 1-based index", () => {
    render(<CitationRef citation={citation} index={2} />);
    expect(screen.getByRole("button", { name: /citation 2/i })).toHaveTextContent("2");
  });

  it("opens the viewer popover with excerpt, source and location on click", async () => {
    render(<CitationRef citation={citation} index={1} />);
    await userEvent.click(screen.getByRole("button", { name: /citation 1/i }));

    expect(await screen.findByText("security-whitepaper.md")).toBeInTheDocument();
    expect(screen.getByText("Security > Encryption")).toBeInTheDocument();
    expect(
      screen.getByText("All customer data is encrypted at rest with AES-256."),
    ).toBeInTheDocument();
  });
});

describe("CitationList", () => {
  it("renders nothing for an empty list", () => {
    const { container } = render(<CitationList citations={[]} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("renders a numbered chip per citation", () => {
    render(
      <CitationList
        citations={[citation, { source_id: "web-1", excerpt: "web excerpt" }]}
      />,
    );
    expect(screen.getByText("Sources:")).toBeInTheDocument();
    expect(screen.getByText("security-whitepaper.md")).toBeInTheDocument();
    expect(screen.getByText("Web source web-1")).toBeInTheDocument();
  });
});
