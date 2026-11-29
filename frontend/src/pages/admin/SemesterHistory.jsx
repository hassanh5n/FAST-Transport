// Every semester's record: which students rode which bus, with export and delete.
import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import PageShell, { PageTitle } from "../../components/PageShell";
import Table from "../../components/Table";
import { Banner, Pill, Spinner } from "../../components/ui";
import { DeleteSemesterDialog } from "../../components/SemesterDialogs";
import { downloadSemesterExport } from "../../utils/semesterExport";
import { colors, fonts, radius, btn, input as inputStyle } from "../../theme";
import { getSemesters, getSemesterHistory, seatSemesterStudent } from "../../services/transportService";
import { can } from "../../utils/permissions";

const PAYMENT_VARIANT = { Verified: "success", Paid: "info", Unpaid: "warning", "No challan": "neutral" };

const studentColumns = [
  { key: "seat", label: "Seat", render: (r) => r.seat ?? "—" },
  { key: "name", label: "Name" },
  { key: "roll_number", label: "Roll No.", render: (r) => r.roll_number || r.user_type },
  { key: "stop", label: "Stop" },
  { key: "status", label: "Registration" },
  { key: "payment", label: "Payment", render: (r) => <Pill label={r.payment} variant={PAYMENT_VARIANT[r.payment] || "neutral"} /> },
  { key: "amount", label: "Amount", render: (r) => (r.amount ? `PKR ${r.amount}` : "—") },
];
const SEAT_ACTION_LABEL = { seat: "Give seat", allocate: "Retry seat" };
const SEAT_ACTION_HINT = {
  seat: "Paid but never seated: puts them on the emptiest bus of their route.",
  allocate: "Stuck at Pending: runs the registration step again (seat and a challan at the current fee, or the waiting list).",
};
const isPaid = (r) => r.payment === "Paid" || r.payment === "Verified";

function semesterState(s) {
  if (!s) return null;
  if (s.running) {
    const started = new Date(`${s.start_date}T00:00:00`) <= new Date();
    return started ? { label: "Running", variant: "success" } : { label: "Active, not started", variant: "info" };
  }
  if (s.has_ended) return { label: "Ended", variant: "neutral" };
  return { label: "Not started", variant: "info" };
}

function SemesterHistory() {
  const [params, setParams] = useSearchParams();
  const [semesters, setSemesters] = useState([]);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [exporting, setExporting] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [seating, setSeating] = useState(null);
  const [notice, setNotice] = useState(null);
  const [reloadKey, setReloadKey] = useState(0);
  const canSeat = can("seats", "manage");

  const selectedId = params.get("semester") || "";

  // selectFirst: pick the newest semester (on first visit, or after the shown one is deleted).
  const loadSemesters = (selectFirst = !params.get("semester")) =>
    getSemesters()
      .then((res) => {
        const list = [...res.data].sort((a, b) => (b.start_date || "").localeCompare(a.start_date || ""));
        setSemesters(list);
        if (selectFirst) setParams(list.length ? { semester: String(list[0].id) } : {}, { replace: true });
      })
      .catch(() => setError("Failed to load semesters."));

  useEffect(() => { loadSemesters(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!selectedId) { setData(null); return undefined; }
    let current = true;
    setLoading(true);
    setError("");
    getSemesterHistory(selectedId)
      .then((res) => { if (current) setData(res.data); })
      .catch((err) => { if (current) { setData(null); setError(err.response?.data?.detail || "Failed to load this semester."); } })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [selectedId, reloadKey]);

  useEffect(() => { setNotice(null); }, [selectedId]);

  const seatStudent = async (row) => {
    setSeating(row.registration_id);
    setNotice(null);
    try {
      const res = await seatSemesterStudent(selectedId, row.registration_id);
      const r = res.data;
      setNotice({
        variant: "success",
        text: r.seat
          ? `${row.name}: seat ${r.seat} on ${r.bus} (${r.status}).`
          : `${row.name}: every bus on the route is full, so they are on the waiting list (not charged).`,
      });
      setReloadKey((k) => k + 1);
    } catch (err) {
      setNotice({ variant: "danger", text: `${row.name}: ${err.response?.data?.detail || "could not seat this student."}` });
    } finally {
      setSeating(null);
    }
  };

  const unseatedColumns = [
    ...studentColumns.filter((c) => c.key !== "seat"),
    { key: "waitlist", label: "Waiting list", render: (r) => r.waitlist || "—" },
    ...(canSeat ? [{
      key: "seat_action", label: "",
      render: (r) => r.seat_action ? (
        <button
          type="button"
          style={{ ...btn.primary, padding: "6px 12px", fontSize: "12px" }}
          title={SEAT_ACTION_HINT[r.seat_action]}
          disabled={seating !== null}
          onClick={() => seatStudent(r)}
        >
          {seating === r.registration_id ? "Working…" : SEAT_ACTION_LABEL[r.seat_action]}
        </button>
      ) : null,
    }] : []),
  ];

  const selected = semesters.find((s) => String(s.id) === selectedId);

  // Text filter across every route and bus; routes with no match are hidden.
  const routes = useMemo(() => {
    if (!data) return [];
    const q = query.trim().toLowerCase();
    if (!q) return data.routes;
    const hit = (st) => [st.name, st.roll_number, st.email, st.stop].some((v) => String(v || "").toLowerCase().includes(q));
    return data.routes
      .map((r) => ({
        ...r,
        buses: r.buses
          .map((b) => (`${b.bus} ${b.driver}`.toLowerCase().includes(q) || r.route.toLowerCase().includes(q)
            ? b : { ...b, students: b.students.filter(hit) }))
          .filter((b) => b.students.length || `${b.bus} ${b.driver}`.toLowerCase().includes(q) || r.route.toLowerCase().includes(q)),
        unseated: r.unseated.filter(hit),
      }))
      .filter((r) => r.buses.length || r.unseated.length);
  }, [data, query]);

  const doExport = async () => {
    if (!selected) return;
    setExporting(true);
    try { await downloadSemesterExport(selected); }
    catch { alert("Export failed."); }
    finally { setExporting(false); }
  };

  const state = semesterState(data?.semester);
  const sum = data?.summary;

  return (
    <PageShell role="staff" title="Admin — Semester History">
      <PageTitle sub="Each semester's routes, buses, drivers and the students who rode them. Export to Excel or delete an ended semester.">
        Semester History
      </PageTitle>

      <div style={st.toolbar}>
        <select
          value={selectedId}
          onChange={(e) => { setQuery(""); setParams({ semester: e.target.value }); }}
          aria-label="Semester"
          style={{ ...inputStyle, width: "auto", minWidth: "200px", cursor: "pointer" }}
        >
          {semesters.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search student, roll no., bus, driver, route…"
          aria-label="Search this semester"
          style={{ ...inputStyle, flex: "1 1 260px", maxWidth: "420px" }}
        />
        <div style={{ flex: "1 1 auto" }} />
        <button type="button" style={btn.ghost} onClick={doExport} disabled={!data || exporting}>
          {exporting ? "Exporting…" : "Export to Excel"}
        </button>
        <button type="button" style={btn.danger} onClick={() => setDeleting(true)} disabled={!selected}>
          Delete semester
        </button>
      </div>

      {error && <Banner variant="danger">{error}</Banner>}
      {notice && <Banner variant={notice.variant}>{notice.text}</Banner>}
      {loading && <Spinner />}

      {!loading && data && (
        <>
          <div style={st.header}>
            <span style={st.semName}>{data.semester.name}</span>
            {state && <Pill label={state.label} variant={state.variant} />}
            <span style={st.dates}>{data.semester.start_date} → {data.semester.end_date}</span>
          </div>

          <div style={st.stats}>
            <Stat label="Registrations" value={sum.registrations} />
            <Stat label="Seated" value={sum.seated} />
            <Stat label="Paid" value={sum.paid} />
            <Stat label="Fees collected" value={`PKR ${Number(sum.collected).toLocaleString()}`} />
            <Stat label="Routes" value={sum.routes} />
            <Stat label="Buses" value={sum.buses} />
          </div>

          {sum.paid_without_seat > 0 && (
            <Banner variant="warning">
              {sum.paid_without_seat} student{sum.paid_without_seat === 1 ? " has" : "s have"} paid but {sum.paid_without_seat === 1 ? "has" : "have"} no seat
              (registered before seats were given at registration).
              {canSeat && data.semester.running ? " Use Give seat under each route's “Without a seat” list." : ""}
            </Banner>
          )}

          {routes.length === 0 && (
            <Banner variant="info">{query ? "Nothing matches this search." : "No buses or registrations were recorded in this semester."}</Banner>
          )}

          {routes.map((r) => (
            <details key={r.route_id} open={routes.length <= 3 || !!query} style={st.route}>
              <summary style={st.routeSummary}>
                <span style={st.routeName}>{r.route}</span>
                <span style={st.routeMeta}>
                  {r.buses.length} bus{r.buses.length === 1 ? "" : "es"} ·{" "}
                  {r.buses.reduce((n, b) => n + b.students.length, 0)} seated
                  {r.unseated.length > 0 && ` · ${r.unseated.length} without a seat`}
                </span>
              </summary>
              <div style={st.routeBody}>
                {r.buses.map((b) => (
                  <div key={b.assignment_id} style={st.bus}>
                    <div style={st.busHeader}>
                      <strong>{b.bus}</strong>
                      <span style={st.muted}>Driver: {b.driver}{b.driver_phone && b.driver_phone !== "N/A" ? ` (${b.driver_phone})` : ""}</span>
                      <span style={st.muted}>{b.students.length} / {b.capacity} seats</span>
                    </div>
                    <Table columns={studentColumns} rows={b.students} emptyMessage="No students on this bus." />
                  </div>
                ))}
                {r.unseated.length > 0 && (
                  <div style={st.bus}>
                    <div style={st.busHeader}><strong>Without a seat</strong><span style={st.muted}>registered on this route but not on any of its buses</span></div>
                    <Table
                      columns={unseatedColumns}
                      rows={[...r.unseated].sort((a, b) => Number(isPaid(b) && !!b.seat_action) - Number(isPaid(a) && !!a.seat_action))}
                    />
                  </div>
                )}
              </div>
            </details>
          ))}
        </>
      )}

      {deleting && selected && (
        <DeleteSemesterDialog
          semester={selected}
          onClose={() => setDeleting(false)}
          onDeleted={() => {
            setDeleting(false);
            setData(null);
            loadSemesters(true);
          }}
        />
      )}
    </PageShell>
  );
}

function Stat({ label, value }) {
  return (
    <div style={st.stat}>
      <div style={st.statValue}>{value}</div>
      <div style={st.statLabel}>{label}</div>
    </div>
  );
}

const st = {
  toolbar: { display: "flex", flexWrap: "wrap", gap: "10px", alignItems: "center", marginBottom: "18px" },
  header: { display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap", marginBottom: "12px" },
  semName: { fontFamily: fonts.heading, fontSize: "18px", fontWeight: 700, color: colors.textPrimary },
  dates: { fontSize: "13px", color: colors.textMuted },
  stats: { display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: "10px", marginBottom: "20px" },
  stat: { background: "#fff", border: `1px solid ${colors.borderLight}`, borderRadius: radius.lg, padding: "12px 14px" },
  statValue: { fontFamily: fonts.heading, fontSize: "20px", fontWeight: 700, color: colors.textPrimary },
  statLabel: { fontSize: "11px", textTransform: "uppercase", letterSpacing: "0.04em", color: colors.textSecondary, marginTop: "2px" },
  route: { background: "#fff", border: `1px solid ${colors.borderLight}`, borderRadius: radius.lg, marginBottom: "12px" },
  routeSummary: { cursor: "pointer", padding: "14px 18px", display: "flex", gap: "12px", alignItems: "baseline", flexWrap: "wrap" },
  routeName: { fontWeight: 700, fontSize: "15px", color: colors.textPrimary },
  routeMeta: { fontSize: "12.5px", color: colors.textSecondary },
  routeBody: { padding: "0 18px 16px" },
  bus: { marginTop: "12px" },
  busHeader: { display: "flex", gap: "14px", alignItems: "baseline", flexWrap: "wrap", marginBottom: "8px", fontSize: "13.5px" },
  muted: { color: colors.textMuted, fontSize: "12.5px" },
};

export default SemesterHistory;
