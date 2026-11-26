import { IconDownload } from "@/components/icons";

const FORMATS = [
  ["csv", "CSV", "Spreadsheet"],
  ["json", "JSON", "Every field, for scripts"],
  ["sarif", "SARIF", "GitHub code scanning, DefectDojo, IDEs"],
] as const;

/** Download links for the findings export (plain GETs: the session cookie authenticates them). */
export default function ExportButtons({ runId }: { runId?: number }) {
  const q = runId != null ? `&run_id=${runId}` : "";
  return (
    <div className="row" style={{ gap: 6 }}>
      {FORMATS.map(([f, label, title]) => (
        <a key={f} className="btn sm" href={`/api/findings/export?format=${f}${q}`} download title={`Export findings as ${label}: ${title}`}>
          <IconDownload size={13} />{label}
        </a>
      ))}
    </div>
  );
}
