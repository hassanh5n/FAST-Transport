import { exportSemester } from "../services/transportService";

// Download a semester's .xlsx (Summary, All students, one sheet per bus).
export async function downloadSemesterExport(semester) {
  const res = await exportSemester(semester.id);
  const url = URL.createObjectURL(res.data);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${String(semester.name || "semester").replace(/[^A-Za-z0-9]+/g, "_")}_transport.xlsx`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
