import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import PageShell, { PageTitle } from "../../components/PageShell";
import Table from "../../components/Table";
import { ConfirmModal, FormModal, FormCard, Field, SectionBlock, Pill } from "../../components/ui";
import { inputStyle, selectStyle } from "../../styles/formStyles";
import { colors, fonts, radius, btn } from "../../theme";
import {
  getContractors, createContractor, updateContractor, deleteContractor, getContractorDeleteImpact,
} from "../../services/transportService";
import { can } from "../../utils/permissions";

const actionBtn = { ...btn.ghost, padding: "7px 12px", fontSize: "12px" };
const EMPTY = { name: "", phone: "" };

// "name: A contractor with this name already exists." from a DRF error body.
const errText = (err) => {
  const data = err.response?.data;
  if (!data) return err.message;
  if (typeof data === "string") return data;
  if (data.detail) return data.detail;
  return Object.entries(data).map(([k, v]) => `${k}: ${[].concat(v).join(" ")}`).join("\n");
};

function StatCard({ label, value }) {
  return (
    <div style={{ background: "#fff", border: `1px solid ${colors.borderLight}`, borderRadius: radius.lg, padding: "14px 20px", minWidth: "130px", boxShadow: "0 1px 3px rgba(11,45,66,0.06)", flex: "1 1 130px" }}>
      <div style={{ fontSize: "11px", fontWeight: "600", color: colors.textMuted, textTransform: "uppercase", letterSpacing: "0.06em" }}>{label}</div>
      <div style={{ fontSize: "28px", fontWeight: "800", color: colors.textPrimary, fontFamily: fonts.heading, lineHeight: 1.2, marginTop: "4px" }}>{value}</div>
    </div>
  );
}

function DeleteMessage({ contractor, impact }) {
  if (!impact) return <span>Checking what this contractor owns…</span>;
  const { buses, assignments, seat_allocations, drivers, routes } = impact;
  return (
    <div style={{ textAlign: "left" }}>
      <p style={{ margin: "0 0 8px" }}>
        <strong>All buses of {contractor.name} will also be deleted.</strong> This cannot be undone.
      </p>
      <ul style={{ margin: 0, paddingLeft: 18, lineHeight: 1.6 }}>
        <li>
          {buses.length} bus{buses.length === 1 ? "" : "es"} deleted
          {buses.length > 0 && <>: {buses.slice(0, 8).join(", ")}{buses.length > 8 ? ` and ${buses.length - 8} more` : ""}</>}
        </li>
        {assignments > 0 && <li>{assignments} route assignment{assignments === 1 ? "" : "s"} on those buses removed</li>}
        {seat_allocations > 0 && <li>{seat_allocations} student seat{seat_allocations === 1 ? "" : "s"} on those buses released</li>}
        {drivers > 0 && <li>{drivers} driver{drivers === 1 ? "" : "s"} kept, but left with no contractor</li>}
        {routes > 0 && <li>{routes} route{routes === 1 ? "" : "s"} kept, but left with no contractor</li>}
      </ul>
    </div>
  );
}

function ContractorsPage() {
  const navigate = useNavigate();
  const canManage = can("fleet", "manage");
  const [contractors, setContractors] = useState([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [busFilter, setBusFilter] = useState("all");
  const [form, setForm] = useState(EMPTY);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState(null);
  const [editForm, setEditForm] = useState(EMPTY);
  const [savingEdit, setSavingEdit] = useState(false);
  const [pendingDelete, setPendingDelete] = useState(null); // { contractor, impact }

  const fetchContractors = () =>
    getContractors()
      .then((res) => setContractors(res.data))
      .catch(() => alert("Failed to fetch contractors."))
      .finally(() => setLoading(false));

  useEffect(() => { fetchContractors(); }, []);

  const rows = useMemo(() => {
    const q = search.trim().toLowerCase();
    return contractors.filter((c) => {
      if (busFilter === "with" && !c.bus_count) return false;
      if (busFilter === "without" && c.bus_count) return false;
      if (busFilter.startsWith("id:") && String(c.id) !== busFilter.slice(3)) return false;
      return !q || c.name.toLowerCase().includes(q) || (c.phone || "").includes(q);
    });
  }, [contractors, search, busFilter]);

  const totalBuses = contractors.reduce((s, c) => s + (c.bus_count || 0), 0);
  const withoutBuses = contractors.filter((c) => !c.bus_count).length;

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!form.name.trim()) { alert("Contractor name is required."); return; }
    setSaving(true);
    try {
      await createContractor({ name: form.name.trim(), phone: form.phone.trim() });
      setForm(EMPTY);
      fetchContractors();
    } catch (err) {
      alert(`Failed to add contractor:\n${errText(err)}`);
    } finally {
      setSaving(false);
    }
  };

  const openEdit = (c) => { setEditing(c); setEditForm({ name: c.name, phone: c.phone || "" }); };

  const handleEditSubmit = async (e) => {
    e.preventDefault();
    if (!editForm.name.trim()) { alert("Contractor name is required."); return; }
    setSavingEdit(true);
    try {
      await updateContractor(editing.id, { name: editForm.name.trim(), phone: editForm.phone.trim() });
      setEditing(null);
      fetchContractors();
    } catch (err) {
      alert(`Failed to update contractor:\n${errText(err)}`);
    } finally {
      setSavingEdit(false);
    }
  };

  const askDelete = async (c) => {
    setPendingDelete({ contractor: c, impact: null });
    try {
      const res = await getContractorDeleteImpact(c.id);
      setPendingDelete((p) => (p?.contractor.id === c.id ? { ...p, impact: res.data } : p));
    } catch (err) {
      setPendingDelete(null);
      alert(`Could not check this contractor's buses:\n${errText(err)}`);
    }
  };

  const confirmDelete = async () => {
    if (!pendingDelete?.impact) return; // wait until the user has seen what goes
    try {
      await deleteContractor(pendingDelete.contractor.id);
      setPendingDelete(null);
      fetchContractors();
    } catch (err) {
      alert(`Failed to delete contractor:\n${errText(err)}`);
    }
  };

  const viewBuses = (c) => {
    try { localStorage.setItem("admin.contractor", String(c.id)); } catch { /* filter just won't be preset */ }
    navigate("/admin/buses");
  };

  const columns = [
    { key: "id", label: "ID" },
    { key: "name", label: "Contractor" },
    {
      key: "phone", label: "Phone",
      render: (row) => row.phone || <span style={{ color: colors.textMuted, fontStyle: "italic" }}>Not set</span>,
    },
    {
      key: "bus_count", label: "Buses",
      render: (row) => row.bus_count
        ? <span><strong>{row.bus_count}</strong> <span style={{ color: colors.textMuted }}>({row.active_bus_count} active)</span></span>
        : <Pill label="No buses" variant="neutral" />,
    },
    { key: "driver_count", label: "Drivers" },
    { key: "route_count", label: "Routes" },
    {
      key: "actions", label: "Actions",
      render: (row) => (
        <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
          {row.bus_count > 0 && <button onClick={() => viewBuses(row)} style={actionBtn}>View buses</button>}
          {canManage && <button onClick={() => openEdit(row)} style={actionBtn}>Edit</button>}
          {canManage && (
            <button onClick={() => askDelete(row)} style={{ ...btn.danger, padding: "7px 12px", fontSize: "12px" }}>Delete</button>
          )}
        </div>
      ),
    },
  ];

  return (
    <PageShell role="staff" title="Admin — Contractors">
      {pendingDelete && (
        <ConfirmModal
          title={`Delete ${pendingDelete.contractor.name}?`}
          message={<DeleteMessage {...pendingDelete} />}
          confirmLabel={pendingDelete.impact ? "Yes, delete contractor and buses" : "Checking…"}
          onConfirm={confirmDelete}
          onCancel={() => setPendingDelete(null)}
        />
      )}

      {editing && (
        <FormModal
          title="Edit Contractor"
          sub="Renaming also changes the name shown on its buses, drivers and routes."
          submitLabel="Save Changes"
          loading={savingEdit}
          onClose={() => setEditing(null)}
          onSubmit={handleEditSubmit}
        >
          <Field label="Name" required flex="1 1 200px">
            <input name="name" value={editForm.name} maxLength={50} onChange={(e) => setEditForm({ ...editForm, name: e.target.value })} style={inputStyle} />
          </Field>
          <Field label="Phone" flex="1 1 180px">
            <input name="phone" type="tel" placeholder="e.g. 0300-1234567" value={editForm.phone} maxLength={20} onChange={(e) => setEditForm({ ...editForm, phone: e.target.value })} style={inputStyle} />
          </Field>
        </FormModal>
      )}

      <PageTitle sub="Transport companies that own buses, drivers and routes.">Contractors</PageTitle>

      <div className="stat-cards-row">
        <StatCard label="Contractors" value={contractors.length} />
        <StatCard label="Total Buses" value={totalBuses} />
        <StatCard label="Without Buses" value={withoutBuses} />
      </div>

      <SectionBlock title="Current Contractors" sub="Every contractor in the database with its bus count.">
        <div style={{ display: "flex", gap: 12, flexWrap: "wrap", marginBottom: 14 }}>
          <input
            type="search"
            placeholder="Search by name or phone"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            style={{ ...inputStyle, flex: "1 1 220px", maxWidth: 340 }}
            aria-label="Search contractors"
          />
          <select value={busFilter} onChange={(e) => setBusFilter(e.target.value)} style={{ ...selectStyle, width: "auto", minWidth: 200 }} aria-label="Filter contractors">
            <option value="all">All contractors</option>
            <option value="with">Contractors with buses</option>
            <option value="without">Contractors without buses</option>
            <optgroup label="One contractor">
              {contractors.map((c) => <option key={c.id} value={`id:${c.id}`}>{c.name} ({c.bus_count})</option>)}
            </optgroup>
          </select>
        </div>
        <Table
          columns={columns}
          rows={rows}
          emptyMessage={loading ? "Loading contractors…" : "No contractors match this filter."}
        />
      </SectionBlock>

      {canManage && (
        <FormCard title="Add New Contractor" onSubmit={handleSubmit} submitLabel="Add Contractor" loading={saving}>
          <Field label="Name" required flex="1 1 200px">
            <input name="name" placeholder="e.g. Jadoon" value={form.name} maxLength={50} onChange={(e) => setForm({ ...form, name: e.target.value })} style={inputStyle} />
          </Field>
          <Field label="Phone" flex="1 1 180px">
            <input name="phone" type="tel" placeholder="e.g. 0300-1234567" value={form.phone} maxLength={20} onChange={(e) => setForm({ ...form, phone: e.target.value })} style={inputStyle} />
          </Field>
        </FormCard>
      )}
    </PageShell>
  );
}

export default ContractorsPage;
