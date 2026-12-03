// Only refresh the overview. Approval forms always stay under the reviewer's control.
(() => {
  const stats = document.getElementById("overview-stats");
  if (!stats) return;
  const interval = Number(stats.dataset.pollSeconds) * 1000;
  const feedback = document.getElementById("refresh-feedback");
  let busy = false;
  let timer;

  function schedule() {
    clearTimeout(timer);
    if (!document.hidden) timer = setTimeout(refresh, interval);
  }

  async function refresh() {
    if (busy || document.hidden) return;
    busy = true;
    try {
      const response = await fetch(location.href, {cache: "no-store", signal: AbortSignal.timeout(interval)});
      if (!response.ok) throw new Error();
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      if (!page.getElementById("overview-stats")) {
        location.assign("/login");
        return;
      }
      for (const id of ["overview-stats", "incident-list"]) {
        const section = document.getElementById(id);
        // Keep keyboard focus and an unsubmitted filter selection intact.
        const filter = section.querySelector("select[name=state]");
        const currentState = new URL(location.href).searchParams.get("state") || "";
        if (!section.contains(document.activeElement) && (!filter || filter.value === currentState)) {
          section.replaceWith(page.getElementById(id));
        }
      }
      feedback.hidden = true;
    } catch {
      for (const label of document.querySelectorAll("[data-service-status], [data-freshness]")) {
        label.textContent = "UNKNOWN";
        label.className = "status unknown";
      }
      feedback.textContent = "Dashboard connection lost. Showing the last recorded incidents.";
      feedback.hidden = false;
    } finally {
      busy = false;
      schedule();
    }
  }
  document.addEventListener("visibilitychange", () => document.hidden ? clearTimeout(timer) : refresh());
  schedule();
})();
