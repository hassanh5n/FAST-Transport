// Dialogs for whole-semester work: setting a new semester up, and deleting one.
import { useEffect, useId, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ModalLayer, Banner, Spinner } from "./ui";
import { colors, fonts, radius, btn } from "../theme";
import { inputStyle } from "../styles/formStyles";
import {
  getSemesterSetup,
  deferSemesterSetup,
  getSemesterCopyPlan,
  copySemesterAssignments,
  getSemesterDeletePreview,
  deleteSemester,
} from "../services/transportService";
import { downloadSemesterExport } from "../utils/semesterExport";

const errorText = (err, fallback) => {
  const data = err?.response?.data;
  if (!data) return err?.message || fallback;
  if (typeof data.detail === "string") return data.detail;
  return Object.values(data).flat().join(" ") || fallback;
};

function Dialog({ title, sub, onClose, children, footer, width = "720px" }) {
  const titleId = useId();
  return (
    <ModalLayer onClose={onClose}>
      <div style={s.overlay} onMouseDown={onClose}>
        <div role="dialog" aria-modal="true" aria-labelledby={titleId} style={{ ...s.box, maxWidth: width }} onMouseDown={(e) => e.stopPropagation()}>
          <div style={s.header}>
            <div style={{ minWidth: 0 }}>
              <h3 id={titleId} style={s.title}>{title}</h3>
              {sub && <p style={s.sub}>{sub}</p>}
            </div>
            <button type="button" onClick={onClose} style={s.closeBtn} aria-label="Close dialog">✕</button>
          </div>
          <div style={s.body}>{children}</div>
          {footer && <div style={s.footer}>{footer}</div>}
        </div>
      </div>
    </ModalLayer>
  );
}

// ── New semester setup ───────────────────────────────────────────────────────
// Routes, stops, buses and drivers are shared by every semester; only "which bus and
// driver run which route" belongs to one. This step fills that in for a new semester.
export function SemesterSetupDialog({ semester, onClose, onDone }) {
  const navigate = useNavigate();
  const [setup, setSetup] = useState(null);
  const [mode, setMode] = useState(null); // null | "copy"
  const [plan, setPlan] = useState(null);
  const [chosen, setChosen] = useState(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);

  useEffect(() => {
    getSemesterSetup(semester.id)
      .then((res) => setSetup(res.data))
      .catch((err) => setError(errorText(err, "Could not load the semester.")));
  }, [semester.id]);

  const openCopy = async () => {
    setMode("copy");
    setError("");
    setPlan(null);
    try {
      const res = await getSemesterCopyPlan(semester.id, setup?.previous?.id);
      setPlan(res.data);
      setChosen(new Set(res.data.rows.filter((r) => r.ok).map((r) => r.source_id)));
    } catch (err) {
      setError(errorText(err, "Could not load last semester's buses."));
    }
  };

  const toggle = (id) => {
    const next = new Set(chosen);
    if (next.has(id)) next.delete(id); else next.add(id);
    setChosen(next);
  };

  const doCopy = async () => {
    setBusy(true);
    setError("");
    try {
      const res = await copySemesterAssignments(semester.id, plan.source.id, [...chosen]);
      setResult(res.data);
      onDone?.();
    } catch (err) {
      setError(errorText(err, "Copy failed."));
    } finally {
      setBusy(false);
    }
  };

  const doDefer = async () => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await deferSemesterSetup(semester.id);
      onClose();
    } catch (err) {
      setError(errorText(err, "Could not save your choice. Please try again."));
      setBusy(false);
    }
  };

  const inactive = setup && !setup.semester.is_active;

  if (result) {
    const missing = result.routes_without_bus || [];
    return (
      <Dialog
        title="Buses copied"
        onClose={missing.length ? doDefer : onClose}
        footer={
          <>
            {missing.length > 0 && (
              <button type="button" style={btn.ghost} disabled={busy} onClick={() => navigate("/admin/assignments")}>Open Assignments</button>
            )}
            <button type="button" style={btn.primary} disabled={busy} onClick={missing.length ? doDefer : onClose}>
              {missing.length ? "Later" : "Done"}
            </button>
          </>
        }
      >
        {error && <Banner variant="danger">{error}</Banner>}
        <Banner variant="success">
          {result.created} bus assignment{result.created === 1 ? "" : "s"} copied into {semester.name}.
        </Banner>
        {missing.length > 0 ? (
          <Banner variant="warning">
            These routes still have no bus, so registration cannot open yet: {missing.map((r) => r.name).join(", ")}.
            Assign them on the Assignments page.
          </Banner>
        ) : (
          <p style={s.p}>Every route has a bus. Open registration from the Semesters table when you are ready.</p>
        )}
      </Dialog>
    );
  }

  if (mode === "copy") {
    const rows = plan?.rows || [];
    const okCount = rows.filter((r) => r.ok).length;
    return (
      <Dialog
        title={plan ? `Copy buses from ${plan.source.name}` : "Copy buses"}
        sub="Each row keeps the same bus and driver on the same route. Untick anything you want to change, then assign it on the Assignments page."
        onClose={doDefer}
        width="860px"
        footer={
          <>
            <button type="button" style={btn.ghost} disabled={busy} onClick={() => setMode(null)}>Back</button>
            <button
              type="button"
              style={{ ...btn.primary, opacity: busy || chosen.size === 0 ? 0.6 : 1 }}
              disabled={busy || chosen.size === 0}
              onClick={doCopy}
            >
              {busy ? "Copying…" : `Copy ${chosen.size} of ${okCount}`}
            </button>
          </>
        }
      >
        {error && <Banner variant="danger">{error}</Banner>}
        {!plan && !error && <Spinner />}
        {plan && rows.length === 0 && <p style={s.p}>{plan.source.name} has no bus assignments.</p>}
        {rows.length > 0 && (
          <div style={s.tableWrap}>
            <table style={s.table}>
              <thead>
                <tr>
                  <th style={s.th} />
                  <th style={s.th}>Route</th>
                  <th style={s.th}>Bus</th>
                  <th style={s.th}>Driver</th>
                  <th style={s.th}>Note</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.source_id} style={{ opacity: r.ok ? 1 : 0.6 }}>
                    <td style={s.td}>
                      <input
                        type="checkbox"
                        aria-label={`Copy ${r.route} / ${r.bus}`}
                        checked={chosen.has(r.source_id)}
                        disabled={!r.ok}
                        onChange={() => toggle(r.source_id)}
                      />
                    </td>
                    <td style={s.td}>{r.route}</td>
                    <td style={s.td}>{r.bus} <span style={s.muted}>({r.capacity} seats)</span></td>
                    <td style={s.td}>{r.driver}</td>
                    <td style={{ ...s.td, color: r.ok ? colors.successText : colors.warningText }}>
                      {r.ok ? "Ready" : r.problem}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Dialog>
    );
  }

  return (
    <Dialog
      title={`Set up ${semester.name}`}
      sub="Stops, routes, buses and drivers carry over to every semester. What each semester needs is which bus and driver run each route."
      onClose={doDefer}
      footer={<button type="button" style={btn.ghost} disabled={busy} onClick={doDefer}>Later</button>}
    >
      {error && <Banner variant="danger">{error}</Banner>}
      {!setup && !error && <Spinner />}
      {setup && (
        <>
          {inactive && (
            <Banner variant="warning">
              {setup.other_running
                ? `${setup.other_running.name} is still running (ends ${setup.other_running.end_date}). Activate ${semester.name} after it ends, then come back here to copy buses.`
                : `Activate ${semester.name} first (click its Active pill), then copy buses into it.`}
            </Banner>
          )}
          <p style={s.p}>
            Registration stays closed until you open it. It can only open once every route has a bus
            {setup.routes_without_bus.length > 0 && ` (${setup.routes_without_bus.length} route${setup.routes_without_bus.length === 1 ? "" : "s"} without a bus now)`}.
          </p>
          <div style={s.options}>
            <Option
              title={setup.previous ? `Use ${setup.previous.name}'s buses and drivers` : "Use the previous semester's buses"}
              text={setup.previous
                ? "Same bus and driver on the same routes. You review the list before anything is saved."
                : "No earlier semester has bus assignments to copy."}
              disabled={busy || !setup.previous || inactive}
              onClick={openCopy}
              recommended
            />
            <Option
              title="Switch to a different route plan"
              text="Pick or import a plan on Route Plans, activate it, then assign buses on Assignments (it has one-click auto-assign)."
              disabled={busy}
              onClick={() => navigate("/admin/route-plans")}
            />
            <Option
              title="Start empty"
              text="Assign every route's bus and driver yourself, or use auto-assign, on the Assignments page."
              disabled={busy || inactive}
              onClick={() => navigate("/admin/assignments")}
            />
          </div>
        </>
      )}
    </Dialog>
  );
}

function Option({ title, text, onClick, disabled, recommended }) {
  return (
    <button type="button" onClick={onClick} disabled={disabled} style={{ ...s.option, opacity: disabled ? 0.55 : 1, cursor: disabled ? "not-allowed" : "pointer" }}>
      <span style={s.optionTitle}>
        {title}
        {recommended && !disabled && <span style={s.badge}>Recommended</span>}
      </span>
      <span style={s.optionText}>{text}</span>
    </button>
  );
}

// ── Delete ───────────────────────────────────────────────────────────────────
const COUNT_LABELS = {
  transport_registrations: "transport registrations",
  semester_registrations: "semester registrations",
  seat_allocations: "seat allocations",
  challans: "challans",
  fee_verifications: "fee records",
  waitlist_entries: "waiting-list entries",
  route_change_requests: "route change requests",
  bus_assignments: "bus assignments",
};

export function DeleteSemesterDialog({ semester, onClose, onDeleted }) {
  const [preview, setPreview] = useState(null);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    getSemesterDeletePreview(semester.id)
      .then((res) => setPreview(res.data))
      .catch((err) => setError(errorText(err, "Could not check this semester.")));
  }, [semester.id]);

  const confirmText = preview?.semester.confirm_text ?? semester.name;
  const matches = typed.trim() === String(confirmText).trim();

  const doExport = async () => {
    setExporting(true);
    try { await downloadSemesterExport(semester); }
    catch (err) { setError(errorText(err, "Export failed.")); }
    finally { setExporting(false); }
  };

  const doDelete = async () => {
    setBusy(true);
    setError("");
    try {
      await deleteSemester(semester.id, typed.trim());
      onDeleted?.();
    } catch (err) {
      setError(errorText(err, "Delete failed."));
      setBusy(false);
    }
  };

  const counts = preview ? Object.entries(preview.counts).filter(([, n]) => n > 0) : [];

  return (
    <Dialog
      title={`Delete ${semester.name}?`}
      onClose={onClose}
      width="560px"
      footer={
        <>
          <button type="button" style={btn.ghost} onClick={onClose}>Cancel</button>
          {preview?.deletable && (
            <button
              type="button"
              style={{ ...btn.danger, opacity: !matches || busy ? 0.55 : 1, cursor: !matches || busy ? "not-allowed" : "pointer" }}
              disabled={!matches || busy}
              onClick={doDelete}
            >
              {busy ? "Deleting…" : "Delete semester"}
            </button>
          )}
        </>
      }
    >
      {error && <Banner variant="danger">{error}</Banner>}
      {!preview && !error && <Spinner />}
      {preview && !preview.deletable && (
        <Banner variant="warning">{preview.reasons.join(" ")}</Banner>
      )}
      {preview?.deletable && (
        <>
          <p style={s.p}>This permanently removes the semester and everything recorded in it:</p>
          {counts.length ? (
            <ul style={s.list}>
              {counts.map(([key, n]) => <li key={key}><strong>{n}</strong> {COUNT_LABELS[key] || key}</li>)}
            </ul>
          ) : (
            <p style={s.p}>No registrations or assignments were recorded.</p>
          )}
          <p style={s.p}>
            Buses, routes, stops, drivers and student accounts are not touched.
            {preview.kept.complaints_unlinked > 0 && ` ${preview.kept.complaints_unlinked} complaint(s) are kept but no longer linked to a semester.`}
          </p>
          <div style={{ marginBottom: "14px" }}>
            <button type="button" style={btn.ghost} onClick={doExport} disabled={exporting}>
              {exporting ? "Exporting…" : "Download Excel export first"}
            </button>
          </div>
          <label style={s.label}>
            Type <strong>{confirmText}</strong> to confirm
            <input value={typed} onChange={(e) => setTyped(e.target.value)} style={{ ...inputStyle, marginTop: "6px" }} autoComplete="off" />
          </label>
        </>
      )}
    </Dialog>
  );
}

const s = {
  overlay: {
    position: "fixed", inset: 0, background: "rgba(11,45,66,0.45)",
    display: "flex", alignItems: "center", justifyContent: "center",
    zIndex: 1000, backdropFilter: "blur(3px)", padding: "12px",
  },
  box: {
    background: "#fff", borderRadius: radius.xl, width: "100%",
    padding: "clamp(18px, 4vw, 26px)", boxShadow: "0 24px 64px rgba(11,45,66,0.22)",
    maxHeight: "calc(100dvh - 24px)", overflowY: "auto", overscrollBehavior: "contain",
    display: "flex", flexDirection: "column", gap: "14px",
  },
  header: { display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "16px" },
  title: { margin: 0, fontSize: "17px", fontWeight: 700, color: colors.textPrimary, fontFamily: fonts.heading },
  sub: { margin: "6px 0 0", fontSize: "13px", color: colors.textSecondary, lineHeight: 1.55 },
  closeBtn: { ...btn.ghost, width: "36px", height: "36px", padding: 0, borderRadius: radius.pill, flex: "0 0 auto" },
  body: { fontSize: "13.5px", color: colors.textPrimary },
  footer: { display: "flex", justifyContent: "flex-end", gap: "10px", flexWrap: "wrap" },
  p: { margin: "0 0 12px", lineHeight: 1.6, color: colors.textSecondary },
  options: { display: "flex", flexDirection: "column", gap: "10px" },
  option: {
    textAlign: "left", background: "#fff", border: `1px solid ${colors.borderMid}`,
    borderRadius: radius.lg, padding: "14px 16px", display: "flex", flexDirection: "column", gap: "4px",
  },
  optionTitle: { fontWeight: 700, fontSize: "14px", color: colors.textPrimary, display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" },
  optionText: { fontSize: "12.5px", color: colors.textSecondary, lineHeight: 1.5 },
  badge: {
    fontSize: "10.5px", fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.04em",
    background: colors.successBg, color: colors.successText, borderRadius: radius.pill, padding: "2px 8px",
  },
  tableWrap: { overflowX: "auto", border: `1px solid ${colors.borderLight}`, borderRadius: radius.md },
  table: { width: "100%", borderCollapse: "collapse", fontSize: "13px" },
  th: {
    textAlign: "left", padding: "9px 12px", background: colors.tableHeaderBg, color: colors.textSecondary,
    fontSize: "11px", textTransform: "uppercase", letterSpacing: "0.04em", fontWeight: 700,
    borderBottom: `1px solid ${colors.borderLight}`,
  },
  td: { padding: "9px 12px", borderBottom: `1px solid ${colors.tableRowBorder}`, verticalAlign: "top" },
  muted: { color: colors.textMuted, fontSize: "12px" },
  list: { margin: "0 0 12px", paddingLeft: "20px", lineHeight: 1.8, color: colors.textPrimary },
  label: { display: "block", fontSize: "13px", color: colors.textSecondary },
};
