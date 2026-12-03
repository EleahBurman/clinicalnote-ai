// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, cleanup } from "@testing-library/react";
import SimilarNotes from "./SimilarNotes";
import { findSimilarNotes } from "../api";
import type { SimilarNote } from "../api";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function note(overrides: Partial<SimilarNote> = {}): SimilarNote {
  return {
    id: Math.random().toString(),
    excerpt: "Patient reported trouble sleeping.",
    therapist_name: null,
    session_date: null,
    distance: 0.5,
    ...overrides,
  };
}

// ---------- SimilarNotes component ----------

describe("SimilarNotes", () => {
  it("shows the title", () => {
    render(<SimilarNotes notes={[]} />);
    expect(screen.getByText("Similar Past Notes")).toBeTruthy();
  });

  it("shows empty message for an empty list", () => {
    render(<SimilarNotes notes={[]} />);
    expect(screen.getByText("No similar past notes yet.")).toBeTruthy();
  });

  it("shows empty message for null", () => {
    render(<SimilarNotes notes={null} />);
    expect(screen.getByText("No similar past notes yet.")).toBeTruthy();
  });

  it("shows empty message when prop is missing", () => {
    render(<SimilarNotes />);
    expect(screen.getByText("No similar past notes yet.")).toBeTruthy();
  });

  it("renders each excerpt in order", () => {
    render(<SimilarNotes notes={[note({ excerpt: "First note" }), note({ excerpt: "Second note" })]} />);
    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0].textContent).toContain("First note");
    expect(items[1].textContent).toContain("Second note");
  });

  it("hides empty message when there are notes", () => {
    render(<SimilarNotes notes={[note()]} />);
    expect(screen.queryByText("No similar past notes yet.")).toBeNull();
  });

  it("shows therapist name and date when present", () => {
    render(<SimilarNotes notes={[note({ therapist_name: "Dr. Lee", session_date: "2026-11-30" })]} />);
    expect(screen.getByText("Dr. Lee · 2026-11-30")).toBeTruthy();
  });

  it("shows only therapist name when date is null", () => {
    render(<SimilarNotes notes={[note({ therapist_name: "Dr. Lee" })]} />);
    expect(screen.getByText("Dr. Lee")).toBeTruthy();
  });

  it("shows only date when therapist name is null", () => {
    render(<SimilarNotes notes={[note({ session_date: "2026-11-30" })]} />);
    expect(screen.getByText("2026-11-30")).toBeTruthy();
  });

  it("does not show a stray separator when both are null", () => {
    render(<SimilarNotes notes={[note()]} />);
    expect(screen.queryByText("·")).toBeNull();
  });

  // Boundary values for the match labels
  it.each([
    [0, "Strong match"],
    [0.99, "Strong match"],
    [1.0, "Possible match"],
    [1.49, "Possible match"],
    [1.5, "Weak match"],
    [4, "Weak match"],
    [-0.1, "Strong match"],
  ])("distance %s shows %s", (distance, label) => {
    render(<SimilarNotes notes={[note({ distance })]} />);
    expect(screen.getByText(label)).toBeTruthy();
  });

  it("renders a very large list", () => {
    const many = Array.from({ length: 200 }, (_, i) => note({ id: `id-${i}`, excerpt: `Note ${i}` }));
    render(<SimilarNotes notes={many} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(200);
  });

  it("renders unicode excerpts", () => {
    render(<SimilarNotes notes={[note({ excerpt: "Paciente habló de estrés 😟" })]} />);
    expect(screen.getByText("Paciente habló de estrés 😟")).toBeTruthy();
  });

  it("renders an empty excerpt without crashing", () => {
    render(<SimilarNotes notes={[note({ excerpt: "" })]} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
  });
});

// ---------- findSimilarNotes API helper ----------

function mockFetch(response: Partial<Response> & { json?: () => Promise<unknown> }) {
  const fn = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({}), ...response });
  vi.stubGlobal("fetch", fn);
  return fn;
}

describe("findSimilarNotes", () => {
  it("POSTs to /similar with notes and n_results", async () => {
    const fetchMock = mockFetch({ json: async () => ({ results: [] }) });
    await findSimilarNotes("can't sleep", 5);
    const [url, options] = fetchMock.mock.calls[0];
    expect(String(url).endsWith("/similar")).toBe(true);
    expect(options.method).toBe("POST");
    expect(JSON.parse(options.body)).toEqual({ raw_notes: "can't sleep", n_results: 5 });
  });

  it("defaults n_results to 3", async () => {
    const fetchMock = mockFetch({ json: async () => ({ results: [] }) });
    await findSimilarNotes("notes");
    expect(JSON.parse(fetchMock.mock.calls[0][1].body).n_results).toBe(3);
  });

  it("returns the results array", async () => {
    const results = [note({ excerpt: "match" })];
    mockFetch({ json: async () => ({ results }) });
    expect(await findSimilarNotes("notes")).toEqual(results);
  });

  it("returns an empty array when results is missing", async () => {
    mockFetch({ json: async () => ({}) });
    expect(await findSimilarNotes("notes")).toEqual([]);
  });

  it("throws on a server error", async () => {
    mockFetch({ ok: false, status: 500 });
    await expect(findSimilarNotes("notes")).rejects.toThrow("500");
  });

  it("throws on a 400 (whitespace-only notes)", async () => {
    mockFetch({ ok: false, status: 400 });
    await expect(findSimilarNotes("   ")).rejects.toThrow("400");
  });

  it("rejects on a network failure", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(findSimilarNotes("notes")).rejects.toThrow("Failed to fetch");
  });

  it("sends very large notes intact", async () => {
    const fetchMock = mockFetch({ json: async () => ({ results: [] }) });
    const big = "word ".repeat(50_000);
    await findSimilarNotes(big);
    expect(JSON.parse(fetchMock.mock.calls[0][1].body).raw_notes).toBe(big);
  });
});