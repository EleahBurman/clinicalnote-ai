import type { SimilarNote } from "../api";

// Chroma distance: lower = more similar
function matchLabel(distance: number): { text: string; className: string } {
  if (distance < 1.0) return { text: "Strong match", className: "bg-teal-100 text-teal-700" };
  if (distance < 1.5) return { text: "Possible match", className: "bg-amber-100 text-amber-700" };
  return { text: "Weak match", className: "bg-gray-100 text-gray-500" };
}

export default function SimilarNotes({ notes }: { notes?: SimilarNote[] | null }) {
  const list = notes ?? [];

  return (
    <div className="bg-white rounded-2xl shadow p-6">
      <h2 className="text-lg font-semibold text-gray-800">Similar Past Notes</h2>
      <p className="text-xs text-gray-400 mb-4">Found by meaning, not exact words</p>

      {list.length === 0 ? (
        <p className="text-sm text-gray-400">No similar past notes yet.</p>
      ) : (
        <ul className="space-y-3">
          {list.map((note) => {
            const label = matchLabel(note.distance);
            return (
              <li key={note.id} className="border border-gray-100 rounded-xl p-4">
                <div className="flex items-center justify-between gap-2 mb-2">
                  <span className={`text-xs font-medium px-2 py-0.5 rounded-full ${label.className}`}>
                    {label.text}
                  </span>
                  <span className="text-xs text-gray-400">
                    {[note.therapist_name, note.session_date].filter(Boolean).join(" · ")}
                  </span>
                </div>
                <p className="text-sm text-gray-600">{note.excerpt}</p>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}