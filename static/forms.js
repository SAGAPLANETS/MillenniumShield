// A different tab can rotate the CSRF cookie after this page was rendered.
// Refresh only the masked token. Never replay a rejected POST.
(() => {
  if (!window.fetch || !HTMLFormElement.prototype.requestSubmit) return;
  const pending = new WeakSet();
  const ready = new WeakSet();

  document.addEventListener("submit", async (event) => {
    const form = event.target;
    if (event.defaultPrevented || form.method !== "post" || ready.delete(form)) return;
    const field = form.elements.namedItem("csrfmiddlewaretoken");
    if (!field) return;
    event.preventDefault();
    if (pending.has(form)) return;
    pending.add(form);
    const submitter = event.submitter;
    try {
      const response = await fetch("/api/v1/csrf", {
        mode: "same-origin", credentials: "same-origin", cache: "no-store", redirect: "error",
      });
      if (response.ok) {
        const { token } = await response.json();
        if (typeof token === "string" && token) field.value = token;
      }
    } catch {
      // A server being upgraded can still validate the original form token.
    } finally {
      pending.delete(form);
    }
    if (!form.isConnected || (submitter && submitter.form !== form)) return;
    ready.add(form);
    try {
      form.requestSubmit(submitter || undefined);
    } finally {
      ready.delete(form);
    }
  });
})();
