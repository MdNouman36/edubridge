(() => {
  const token = window.location.hash.length > 1 ? window.location.hash.slice(1) : "";
  if (window.location.hash) {
    window.history.replaceState(null, document.title, window.location.pathname + window.location.search);
  }

  document.querySelectorAll("[data-auth-token-form]").forEach((form) => {
    const tokenInput = form.querySelector('input[name="token"]');
    const status = document.querySelector("[data-token-status]");
    if (!tokenInput) return;
    if (!token) {
      if (status) status.textContent = "Open the one-time link from your email to continue.";
      return;
    }
    tokenInput.value = token;
    if (status) status.textContent = form.dataset.authTokenForm === "verify"
      ? "Link received. Select Verify email to finish."
      : "Link received. Choose a new password to finish.";
  });
})();
