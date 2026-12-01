document.addEventListener("DOMContentLoaded", () => {
  const board = document.querySelector("[data-forecast-board]");
  if (board?.dataset.referenceDate) {
    const jstOffsetMs = 9 * 60 * 60 * 1000;
    let viewDate;
    let dateTimer;
    const revealWeeklyHash = () => {
      const target = document.getElementById(location.hash.slice(1));
      const weeklyDay = target?.closest("[data-week-day]");
      if (weeklyDay && !weeklyDay.open) {
        weeklyDay.open = true;
        target.scrollIntoView();
      }
    };
    const refreshDate = () => {
      window.clearTimeout(dateTimer);
      // JST has no daylight-saving change. UTC getters keep the browser's own zone out of the comparison.
      const jstNow = Date.now() + jstOffsetMs;
      const jstClock = new Date(jstNow);
      const today = jstClock.toISOString().slice(0, 10);
      if (today !== viewDate) {
        viewDate = today;
        const sameDay = today === board.dataset.referenceDate;
        board.querySelectorAll("[data-forecast-relative]").forEach((label) => { label.hidden = !sameDay; });
        board.querySelectorAll("[data-forecast-absolute]").forEach((label) => { label.hidden = sameDay; });
      }
      const millisecondsToMidnight = jstClock.setUTCHours(24, 0, 0, 0) - jstNow;
      dateTimer = window.setTimeout(refreshDate, Math.max(1, millisecondsToMidnight));
    };

    window.addEventListener("hashchange", revealWeeklyHash);
    board.querySelectorAll(".week-proof__link").forEach((link) => {
      link.addEventListener("click", (event) => {
        if (event.button === 0 && !event.metaKey && !event.ctrlKey && !event.altKey && !event.shiftKey) {
          // Back can reload the page instead of restoring its disclosure state.
          history.replaceState(null, "", link.hash);
        }
      });
    });
    refreshDate();
    window.addEventListener("pageshow", refreshDate);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) refreshDate();
    });
    board.dataset.interactive = "true";
    revealWeeklyHash();
  }

  const openDialog = (card) => {
    const dialog = document.getElementById(card.dataset.dialog);
    if (dialog && !dialog.open) dialog.showModal();
  };

  document.querySelectorAll("[data-dialog]").forEach((card) => {
    card.addEventListener("click", () => openDialog(card));
    if (card instanceof HTMLButtonElement) return;
    card.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        openDialog(card);
      }
    });
  });

  document.querySelectorAll(".flight-dialog").forEach((dialog) => {
    dialog.querySelector(".dialog-close").addEventListener("click", () => dialog.close());
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
  });

  if (!board && location.hash.startsWith("#flight-")) {
    const flight = document.getElementById(location.hash.slice(1));
    if (flight?.matches("[data-dialog]")) {
      flight.focus({ preventScroll: true });
      openDialog(flight);
    }
  }
});
