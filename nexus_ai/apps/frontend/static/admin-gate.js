const statusMessage = document.querySelector("#admin-shell-status");
const adminFrame = document.querySelector("#admin-shell-frame");
const token = sessionStorage.getItem("framecraft.access_token");

document.querySelector("#admin-signout").addEventListener("click", () => {
  sessionStorage.removeItem("framecraft.access_token");
  sessionStorage.removeItem("framecraft.role");
  sessionStorage.removeItem("framecraft.active_job");
  window.location.replace("/frontend/");
});

async function loadAdminWorkspace() {
  if (!token) {
    window.location.replace("/frontend/");
    return;
  }
  const response = await fetch("/subscriptions/me", {
    headers: { Authorization: `Bearer ${token}` },
  });
  if ([401, 403].includes(response.status)) {
    sessionStorage.removeItem("framecraft.access_token");
    sessionStorage.removeItem("framecraft.role");
    window.location.replace("/frontend/");
    return;
  }
  if (!response.ok) {
    throw new Error(`Could not verify access (HTTP ${response.status}).`);
  }
  const overview = await response.json();
  if (!["admin", "superuser"].includes(overview.profile?.role)) {
    window.location.replace("/frontend/");
    return;
  }
  sessionStorage.setItem("framecraft.role", overview.profile.role);
  statusMessage.remove();
  adminFrame.src = "/frontend/admin-console?admin_console=1";
  adminFrame.classList.remove("hidden");
}

loadAdminWorkspace().catch((error) => {
  statusMessage.textContent = `Could not verify administrator access: ${error.message}`;
});
