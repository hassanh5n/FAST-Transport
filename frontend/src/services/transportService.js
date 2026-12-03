import api from "./api";

export const getToken = (credentials) => api.post("/api/token/", credentials);
export const getUser = () => api.get("/api/user/");
export const signup = (data) => api.post("/api/signup/", data);
export const forgotPassword = (data) => api.post("/api/forgot-password/", data);
export const resetPassword = (data) => api.post("/api/reset-password/", data);

export const getDashboard = () => api.get("/api/dashboard/");
export const getAdminLiveFleet = () => api.get("/api/admin/live-fleet/");

// transportStatus: "none" | "applying" | "registered", filtered on the server.
export const getStudents = (transportStatus) =>
  api.get("/api/students/", { params: transportStatus ? { transport_status: transportStatus } : {} });

export const getBuses = () => api.get("/api/buses/");
export const createBus = (data) => api.post("/api/buses/", data);
export const updateBus = (id, data) => api.patch(`/api/buses/${id}/`, data);
export const deleteBus = (id) => api.delete(`/api/buses/${id}/`);

export const getDrivers = () => api.get("/api/drivers/");
export const createDriver = (data) => api.post("/api/drivers/", data);
export const updateDriver = (id, data) => api.patch(`/api/drivers/${id}/`, data);
export const deleteDriver = (id) => api.delete(`/api/drivers/${id}/`);

const uploadCsv = (url) => (file) => {
  const form = new FormData();
  form.append("file", file);
  return api.post(url, form, { headers: { "Content-Type": "multipart/form-data" } });
};
export const importBuses = uploadCsv("/api/buses/import/");
export const importDrivers = uploadCsv("/api/drivers/import/");

export const getContractors = () => api.get("/api/contractors/");
export const createContractor = (data) => api.post("/api/contractors/", data);
export const updateContractor = (id, data) => api.patch(`/api/contractors/${id}/`, data);
export const deleteContractor = (id) => api.delete(`/api/contractors/${id}/`);
export const getContractorDeleteImpact = (id) => api.get(`/api/contractors/${id}/delete-impact/`);
export const getRoutes = () => api.get("/api/routes/");
export const getRoutesMap = (config) => api.get("/api/routes/map/", config);
// Saved copy first, then fresh data (see api.getSWR).
export const watchRoutesMap = (onData) => api.getSWR("/api/routes/map/", onData);
export const watchDashboard = (onData) => api.getSWR("/api/dashboard/", onData);
export const buildRouteGeometry = (id) => api.post(`/api/routes/${id}/build-geometry/`);
export const createRoute = (data) => api.post("/api/routes/", data);
export const updateRoute = (id, data) => api.patch(`/api/routes/${id}/`, data);
export const deleteRoute = (id) => api.delete(`/api/routes/${id}/`);
export const getRouteOverview = (id) => api.get(`/api/routes/${id}/overview/`);
export const getRouteMapDetail = (id) => api.get(`/api/routes/${id}/map-detail/`);
export const saveRouteBuilder = (id, data) => api.patch(`/api/routes/${id}/builder/`, data);
export const resolveMapLocation = (data) => api.post("/api/admin/maps/location/", data);
export const previewRouteGeometry = (stopIds) => api.post("/api/admin/maps/route-preview/", { stop_ids: stopIds });

export const getRoutePlans = () => api.get("/api/route-plans/");
export const getRoutePlan = (id) => api.get(`/api/route-plans/${id}/`);
export const updateRoutePlan = (id, data) => api.patch(`/api/route-plans/${id}/`, data);
export const deleteRoutePlan = (id) => api.delete(`/api/route-plans/${id}/`);
export const duplicateRoutePlan = (id, name) => api.post(`/api/route-plans/${id}/duplicate/`, { name });
export const importRoutePlan = (file) => {
  const form = new FormData();
  form.append("file", file);
  return api.post("/api/route-plans/import/", form, { headers: { "Content-Type": "multipart/form-data" } });
};
export const exportRoutePlan = (id, format) => api.get(`/api/route-plans/${id}/export/?file=${format}`, { responseType: "blob" });
// busRoutes: { assignmentId: "new route name" } picked in the activation dialog.
export const previewRoutePlan = (id, busRoutes = {}) =>
  api.get(`/api/route-plans/${id}/preview/`, { params: { bus_routes: JSON.stringify(busRoutes) }, noCache: true });
export const activateRoutePlan = (id, busRoutes = {}) => api.post(`/api/route-plans/${id}/activate/`, { bus_routes: busRoutes });
export const getRoutePlanAttention = () => api.get("/api/route-plans/attention/");

export const getAssignments = () => api.get("/api/route-assignments/");
export const createAssignment = (data) => api.post("/api/route-assignments/", data);
export const updateAssignment = (id, data) => api.patch(`/api/route-assignments/${id}/`, data);
export const deleteAssignment = (id) => api.delete(`/api/route-assignments/${id}/`);
// Karachi traffic incidents. The server fetches them once per refresh period and shares
// the copy with everyone, so asking here never costs a provider request per user.
export const getTrafficAlerts = () => api.get("/api/traffic/alerts/");
// One-click assignment for the active semester: a preview, then the rows the admin kept.
export const getAutoAssignPlan = () => api.get("/api/route-assignments/auto-plan/", { noCache: true });
export const applyAutoAssign = (assignments) => api.post("/api/route-assignments/auto-assign/", { assignments });

export const getSemesters = () => api.get("/api/semesters/");
export const createSemester = (data) => api.post("/api/semesters/", data);
export const updateSemester = (id, data) => api.patch(`/api/semesters/${id}/`, data);
// Deleting needs the semester name typed back; the server also refuses a running semester.
export const deleteSemester = (id, confirm) => api.delete(`/api/semesters/${id}/`, { params: { confirm } });
// New-semester setup: what can be copied from the previous semester, then the copy itself.
export const getSemesterSetup = (id) => api.get(`/api/semesters/${id}/setup/`, { noCache: true });
export const deferSemesterSetup = (id) => api.post(`/api/semesters/${id}/defer-setup/`);
export const getSemesterCopyPlan = (id, sourceId) =>
  api.get(`/api/semesters/${id}/copy-plan/`, { noCache: true, params: sourceId ? { source: sourceId } : undefined });
export const copySemesterAssignments = (id, sourceId, sourceIds) =>
  api.post(`/api/semesters/${id}/copy-assignments/`, { source: sourceId, source_ids: sourceIds });
// Semester history: route -> bus -> students, an .xlsx export, and what a delete would remove.
export const getSemesterHistory = (id) => api.get(`/api/semesters/${id}/history/`, { noCache: true });
export const exportSemester = (id) => api.get(`/api/semesters/${id}/export/`, { noCache: true, responseType: "blob" });
export const getSemesterDeletePreview = (id) => api.get(`/api/semesters/${id}/delete-preview/`, { noCache: true });
// Seat a student the history lists without a seat (paid under the old flow, or stuck at Pending).
export const seatSemesterStudent = (id, registrationId) =>
  api.post(`/api/semesters/${id}/seat-student/`, { registration_id: registrationId });

export const getComplaints = () => api.get("/api/complaints/");
export const createComplaint = (data) => api.post("/api/complaints/", data);
export const resolveComplaint = (id, data) =>
	api.patch(`/api/complaints/${id}/resolve/`, data);

export const getStops = () => api.get("/api/stops/");
export const createStop = (data) => api.post("/api/stops/", data);
export const updateStop = (id, data) => api.patch(`/api/stops/${id}/`, data);
export const deleteStop = (id) => api.delete(`/api/stops/${id}/`);
export const importStops = (file) => {
  const form = new FormData();
  form.append("file", file);
  return api.post("/api/stops/import/", form, { headers: { "Content-Type": "multipart/form-data" } });
};

export const getRouteStops = () => api.get("/api/routestops/");
export const createRouteStop = (data) => api.post("/api/routestops/", data);
export const updateRouteStop = (id, data) => api.patch(`/api/routestops/${id}/`, data);
export const deleteRouteStop = (id) => api.delete(`/api/routestops/${id}/`);

export const getDriverByName = (name) => api.get(`/api/drivers/?search=${name}`);
export const getDriverById = (id) => api.get(`/api/drivers/${id}/public_detail/`)

export const createRegistration = (data) => api.post("/api/transport-registrations/", data);
export const getRegistration = () => api.get("/api/transport-registrations/");
export const getEligibleRouteStops = (semesterId) =>
  api.get(`/api/registration/eligible-route-stops/${semesterId ? `?semester=${semesterId}` : ""}`);
export const updateRegistration = (id, data) => api.patch(`/api/transport-registrations/${id}/`, data);

export const getChallan = (id) => api.get(`/api/transport-registrations/${id}/challan/`);
export const payChallan = (registrationId) =>api.post(`/api/transport-registrations/${registrationId}/challan/pay/`);

export const listFeeVerifications = () => api.get("/api/fee-verifications/list/");
export const verifyFee = (id) => api.post(`/api/fee-verifications/${id}/verify/`);

export const listEligibleSeatAssignments = () =>
	api.get("/api/seat-allocations/eligible-registrations/");
export const assignStudentSeat = (data) => api.post("/api/seat-allocations/assign/", data);
export const listCurrentSeatAllocations = () =>
	api.get("/api/seat-allocations/current-allocations/");
export const reassignStudentSeat = (data) => api.post("/api/seat-allocations/reassign/", data);

export const verifyOtp = (data) =>
  api.post("/api/verify-otp/", data);

export const resendOtp = (data) =>
  api.post("/api/resend-otp/", data);

export const submitRouteChangeRequest = (data) =>
  api.post("/api/route-change-requests/", data);
 
export const cancelRouteChangeRequest = (id) =>
  api.post(`/api/route-change-requests/${id}/cancel/`);
 
export const getMyRouteChangeRequests = () =>
  api.get("/api/route-change-requests/");
 
// Admin
export const listAllRouteChangeRequests = () =>
  api.get("/api/route-change-requests/");
 
export const approveRouteChangeRequest = (id, admin_remarks = "") =>
  api.post(`/api/route-change-requests/${id}/approve/`, { admin_remarks });
 
export const denyRouteChangeRequest = (id, admin_remarks = "") =>
  api.post(`/api/route-change-requests/${id}/deny/`, { admin_remarks });

// ── Stripe Payment + OTP ──
export const createPaymentIntent = (regId) =>
  api.post(`/api/transport-registrations/${regId}/create-payment-intent/`);

export const confirmStripePayment = (regId) =>
  api.post(`/api/transport-registrations/${regId}/confirm-stripe-payment/`);

export const verifyPaymentOtp = (regId, otp) =>
  api.post(`/api/transport-registrations/${regId}/verify-payment-otp/`, { otp });

// ── Notifications ──
export const getNotifications = () => api.get("/api/notifications/");
export const markNotificationRead = (id) =>
  api.post(`/api/notifications/${id}/mark-read/`);
export const markAllNotificationsRead = () =>
  api.post("/api/notifications/mark-all-read/");
export const deleteNotification = (id) =>
  api.delete(`/api/notifications/${id}/`);
export const clearAllNotifications = () =>
  api.delete("/api/notifications/clear-all/");

// ── Waitlist / seat offers ──
export const cancelRegistration = (id) =>
  api.post(`/api/transport-registrations/${id}/cancel/`);
export const getWaitlistStatus = () =>
  api.get("/api/transport-registrations/waitlist-status/");
export const getWaitlist = () => api.get("/api/waitlist/");
export const getWaitlistOverview = () => api.get("/api/waitlist/overview/");
export const fillEmptySeats = (routeId) =>
  api.post("/api/waitlist/fill-empty-seats/", routeId ? { route_id: routeId } : {});

// ── Super admin: admin accounts, roles, activity log ─────────────────────────
export const getAdminModules   = () => api.get("/api/admin-management/modules/");
export const getAdminUsers     = () => api.get("/api/admin-management/admins/");
export const createAdminUser   = (data) => api.post("/api/admin-management/admins/", data);
export const updateAdminUser   = (id, data) => api.patch(`/api/admin-management/admins/${id}/`, data);
export const getAdminRoles     = () => api.get("/api/admin-management/roles/");
export const createAdminRole   = (data) => api.post("/api/admin-management/roles/", data);
export const updateAdminRole   = (id, data) => api.patch(`/api/admin-management/roles/${id}/`, data);
export const deleteAdminRole   = (id) => api.delete(`/api/admin-management/roles/${id}/`);
// params: { actor, module, action, date_from, date_to, q, page, page_size }
export const getActivityLogs   = (params = {}) => api.get("/api/admin-management/activity-logs/", { params });

// ── Driver console ──
export const getDriverOverview = () => api.get("/api/driver/overview/");
export const sendDriverLocation = (data) => api.post("/api/driver/location/", data);
// Trip on a tracker bus without the phone: tracker position + ETAs for the stops left.
export const getDriverTracker = (remaining) => api.get("/api/driver/tracker/", { params: { remaining: remaining.join(",") } });
