// frontend/src/utils/permissions.js
// Client-side view of the admin's role permissions.
// The backend is the real gate (AdminAccessMiddleware) — this only hides UI
// the admin can't use.

const RANK = { none: 0, view: 1, manage: 2 };
export const SEMESTER_HISTORY_MODULES = ["semesters", "students", "export"];

// Save the /api/user/ response after login (or a refresh).
// Where a signed-in user belongs, based on what login stored.
export function homePath() {
  if (localStorage.getItem("is_staff") === "true") return "/admin/dashboard";
  return localStorage.getItem("role") === "driver" ? "/driver/dashboard" : "/student/dashboard";
}

export function storeUserSession(user) {
  localStorage.setItem("role", user.role || (user.is_staff ? "staff" : "student"));
  localStorage.setItem("is_staff", user.is_staff ? "true" : "false");
  localStorage.setItem("is_super_admin", user.is_super_admin ? "true" : "false");
  localStorage.setItem("admin_role", user.admin_role || "");
  localStorage.setItem("permissions", JSON.stringify(user.permissions || {}));
  localStorage.setItem("username", user.username);
  localStorage.setItem("full_name", `${user.first_name || ""} ${user.last_name || ""}`.trim());
  // StudentProfile.user_type: 0 = student, 1 = faculty. Drives "Student" vs "Faculty" labels.
  localStorage.setItem("user_type", user.user_type === 1 ? "faculty" : "student");
  // Site user vs transport user this semester (see utils/transportStatus.js).
  localStorage.setItem("transport_status", user.transport_status?.status || "none");
  window.dispatchEvent(new Event("app:permissions-updated"));
}

// "Faculty" or "Student", for passenger-facing labels (navbar badge, sidebar, console title).
export function passengerLabel() {
  return localStorage.getItem("user_type") === "faculty" ? "Faculty" : "Student";
}

export function isSuperAdmin() {
  return localStorage.getItem("is_super_admin") === "true";
}

export function getPermissions() {
  try {
    return JSON.parse(localStorage.getItem("permissions") || "{}");
  } catch {
    return {};
  }
}

// can("complaints")            -> may view
// can("complaints", "manage")  -> may reply / edit
// can(["fees", "export"])      -> any of them
export function can(module, level = "view") {
  if (!module) return true;
  if (isSuperAdmin()) return true;
  const perms = getPermissions();
  const modules = Array.isArray(module) ? module : [module];
  return modules.some((m) => (RANK[perms[m]] || 0) >= RANK[level]);
}

export function roleLabel() {
  if (isSuperAdmin()) return "Super Admin";
  return localStorage.getItem("admin_role") || "Admin";
}
