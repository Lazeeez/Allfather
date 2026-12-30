(() => {
  const BTN_ID = "allfather-gh-btn";
  const RESERVED = new Set([
    "settings",
    "notifications",
    "explore",
    "marketplace",
    "topics",
    "trending",
    "collections",
    "sponsors",
    "orgs",
    "organizations",
    "features",
    "pricing",
    "enterprise",
    "login",
    "signup",
    "search",
    "pulls",
    "issues",
    "new",
  ]);

  function targetForUrl(loc) {
    const parts = loc.pathname.split("/").filter(Boolean);
    if (parts.length < 2 || RESERVED.has(parts[0].toLowerCase())) return null;
    const [owner, repo, kind, num] = parts;
    if ((kind === "issues" || kind === "pull") && num && /^\d+$/.test(num)) {
      return {
        url: `https://allfather.dev/${owner}/${repo}/${kind}/${num}`,
        label: kind === "pull" ? "Blast radius (Allfather)" : "Find culprit (Allfather)",
        title: `Open ${owner}/${repo} #${num} in Allfather`,
      };
    }
    if (parts.length === 2 || kind === "tree" || kind === "blob") {
      return {
        url: `https://allfather.dev/${owner}/${repo}`,
        label: "Search in Allfather",
        title: `Search ${owner}/${repo} in Allfather`,
      };
    }
    return null;
  }

  function findMount() {
    return (
      document.querySelector('[data-testid="issue-header-actions"]') ||
      document.querySelector(".gh-header-actions") ||
      document.querySelector("#repository-details-container ul.pagehead-actions") ||
      document.querySelector("ul.pagehead-actions")
    );
  }

  function inject() {
    const info = targetForUrl(window.location);
    const existing = document.getElementById(BTN_ID);
    if (!info) {
      if (existing) existing.remove();
      return;
    }
    if (existing) {
      if (existing.getAttribute("href") === info.url) return;
      existing.remove();
    }
    const mount = findMount();
    if (!mount) return;

    const a = document.createElement("a");
    a.id = BTN_ID;
    a.className = "allfather-gh-btn";
    a.href = info.url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.title = info.title;
    a.textContent = `${info.label} ↗`;

    if (mount.tagName === "UL") {
      const li = document.createElement("li");
      li.appendChild(a);
      mount.prepend(li);
    } else {
      mount.prepend(a);
    }
  }

  let scheduled = false;
  let lastUrl = "";

  function scheduleInject() {
    const existing = document.getElementById(BTN_ID);
    if (existing && window.location.href === lastUrl) {
      const info = targetForUrl(window.location);
      if (info && existing.getAttribute("href") === info.url) return;
    }
    if (scheduled) return;
    scheduled = true;
    const run = () => {
      scheduled = false;
      lastUrl = window.location.href;
      inject();
    };
    if (typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(run);
    } else {
      window.setTimeout(run, 50);
    }
  }

  inject();
  lastUrl = window.location.href;
  document.addEventListener("turbo:load", scheduleInject);
  document.addEventListener("pjax:end", scheduleInject);
  const observer = new MutationObserver(scheduleInject);
  observer.observe(document.documentElement, { childList: true, subtree: true });
})();
