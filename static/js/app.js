document.addEventListener("DOMContentLoaded", () => {
  document.querySelector(".validation-summary")?.focus();
  const sidebar = document.getElementById("app-sidebar");
  const toggle = document.querySelector("[data-toggle-sidebar]");
  const shade = document.querySelector("[data-close-sidebar]");
  const setSidebarOpen = (open) => {
    sidebar?.classList.toggle("sidebar-open", open);
    document.body.classList.toggle("nav-open", open);
    toggle?.setAttribute("aria-expanded", String(open));
    if (toggle) toggle.setAttribute("aria-label", open ? "Close navigation" : "Open navigation");
  };
  const closeSidebar = () => {
    setSidebarOpen(false);
  };
  toggle?.addEventListener("click", () => {
    const open = toggle.getAttribute("aria-expanded") !== "true";
    setSidebarOpen(open);
    if (open) sidebar?.querySelector("a")?.focus();
  });
  shade?.addEventListener("click", closeSidebar);
  document.querySelectorAll(".side-nav a").forEach((link) => link.addEventListener("click", closeSidebar));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && toggle?.getAttribute("aria-expanded") === "true") {
      closeSidebar();
      toggle.focus();
    }
  });

  document.querySelectorAll(".flash-close").forEach((button) => {
    button.addEventListener("click", () => button.closest(".flash")?.remove());
  });

  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (!window.confirm(form.dataset.confirm || "Are you sure?")) event.preventDefault();
    });
  });

  const scholarshipSort = document.getElementById("scholarship-sort");
  const scholarshipResults = document.querySelector(".explorer-results");
  if (scholarshipSort && scholarshipResults) {
    const cards = Array.from(scholarshipResults.querySelectorAll(".scholarship-card"));
    scholarshipSort.addEventListener("change", () => {
      const sorters = {
        recommended: (a, b) => Number(a.dataset.matchOrder) - Number(b.dataset.matchOrder),
        name: (a, b) => a.dataset.name.localeCompare(b.dataset.name),
        provider: (a, b) => a.dataset.provider.localeCompare(b.dataset.provider),
        deadline: (a, b) => a.dataset.deadline.localeCompare(b.dataset.deadline),
      };
      const compare = sorters[scholarshipSort.value] || sorters.recommended;
      cards.slice().sort(compare).forEach((card) => scholarshipResults.append(card));
      const status = document.getElementById("sort-status");
      if (status) status.textContent = `Scholarships sorted by ${scholarshipSort.options[scholarshipSort.selectedIndex].text}.`;
    });
  }

  const publicToggle = document.querySelector("[data-toggle-public-menu]");
  const publicNav = document.querySelector(".public-nav");
  publicToggle?.addEventListener("click", () => {
    const open = publicToggle.getAttribute("aria-expanded") !== "true";
    publicNav?.classList.toggle("public-nav-open", open);
    publicToggle.setAttribute("aria-expanded", String(open));
    publicToggle.setAttribute("aria-label", open ? "Close menu" : "Open menu");
    if (open) publicNav?.querySelector("a")?.focus();
  });
  publicNav?.querySelectorAll("a").forEach((link) => link.addEventListener("click", () => {
    publicNav.classList.remove("public-nav-open");
    publicToggle?.setAttribute("aria-expanded", "false");
    publicToggle?.setAttribute("aria-label", "Open menu");
  }));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && publicToggle?.getAttribute("aria-expanded") === "true") {
      publicNav?.classList.remove("public-nav-open");
      publicToggle.setAttribute("aria-expanded", "false");
      publicToggle.setAttribute("aria-label", "Open menu");
      publicToggle.focus();
    }
  });

  const assistantForm = document.getElementById("assistant-form");
  if (assistantForm) {
    const input = document.getElementById("assistant-input");
    const log = document.getElementById("assistant-messages");
    const errorBox = document.getElementById("assistant-error");
    const typing = document.getElementById("assistant-typing");
    const sendButton = document.getElementById("assistant-send");
    const count = document.getElementById("assistant-char-count");
    const limit = Number(assistantForm.dataset.limit || 2000);
    const csrfToken = document.getElementById("assistant-csrf")?.value || "";
    let conversationId = assistantForm.dataset.conversation || "";

    const addText = (parent, tag, className, text) => {
      const element = document.createElement(tag);
      if (className) element.className = className;
      element.textContent = text || "";
      parent.append(element);
      return element;
    };

    const appendSourceCards = (parent, sources) => {
      if (!Array.isArray(sources) || !sources.length) return;
      const list = addText(parent, "div", "assistant-source-list", "");
      list.setAttribute("aria-label", "Official scholarship sources");
      sources.forEach((source) => {
        const card = addText(list, "article", "assistant-source-card", "");
        const meta = addText(card, "div", "assistant-source-meta", "");
        addText(meta, "span", "", source.provider);
        if (source.eligibility_status) {
          const known = ["eligible", "potential", "insufficient_information", "ineligible"].includes(source.eligibility_status);
          if (known) {
            const status = addText(meta, "span", `status-pill status-${source.eligibility_status.replaceAll("_", "-")}`, {
              eligible: "Likely eligible", potential: "Potential match",
              insufficient_information: "Additional information required", ineligible: "Criteria not met",
            }[source.eligibility_status]);
            status.setAttribute("aria-label", "Profile comparison status");
          }
        }
        addText(card, "strong", "", source.name);
        if (typeof source.match_score_percent === "number") {
          addText(card, "small", "assistant-match-score", `Match score: ${source.match_score_percent}% · ${source.matched_criteria_count} of ${source.scored_criteria_count} scored criteria matched`);
        }
        if (source.benefit) addText(card, "p", "", source.benefit);
        const actions = addText(card, "div", "assistant-source-actions", "");
        const addLink = (label, value) => {
          try {
            const url = new URL(value);
            if (url.protocol !== "https:") return;
            const link = addText(actions, "a", "", label);
            link.href = url.toString();
            link.target = "_blank";
            link.rel = "noopener noreferrer";
          } catch (_error) { /* Ignore any malformed catalog URL. */ }
        };
        addLink("Open official portal ↗", source.official_url);
        if (source.information_url && source.information_url !== source.official_url) {
          addLink("Scheme information ↗", source.information_url);
        }
        const verification = source.information_verified
          ? `Catalog sources checked${source.source_checked_at ? ` ${source.source_checked_at}` : ""}; confirm the latest scheme notice`
          : "Current scheme information is unverified; confirm in the latest official notice";
        const guideline = source.guideline_version ? ` · Linked rules: ${source.guideline_version}` : "";
        addText(card, "small", "", `${verification}${guideline}${source.deadline ? ` · Catalog deadline ${source.deadline}` : " · Check the current notice for the deadline"}`);
      });
    };


    const renderAssistantMarkdown = (container, markdown) => {
      container.replaceChildren();

      const lines = String(markdown || "").replace(/\r\n?/g, "\n").split("\n");
      let paragraph = [];
      let listElement = null;
      let listType = "";
      let codeLines = null;

      const closeList = () => {
        listElement = null;
        listType = "";
      };

      const flushParagraph = () => {
        if (!paragraph.length) return;
        const p = document.createElement("p");
        appendInline(p, paragraph.join(" "));
        container.append(p);
        paragraph = [];
      };

      const appendInline = (parent, text) => {
        const pattern = /(\[([^\]]+)\]\((https:\/\/[^)\s]+)\)|\*\*([^*]+)\*\*|__([^_]+)__|`([^`]+)`|\*([^*]+)\*|_([^_]+)_)/g;
        let last = 0;
        let match;

        while ((match = pattern.exec(text)) !== null) {
          if (match.index > last) {
            parent.append(document.createTextNode(text.slice(last, match.index)));
          }

          let element;
          if (match[2] && match[3]) {
            try {
              const url = new URL(match[3]);
              if (url.protocol === "https:") {
                element = document.createElement("a");
                element.href = url.toString();
                element.target = "_blank";
                element.rel = "noopener noreferrer";
                element.textContent = match[2];
              }
            } catch (_error) { /* Render invalid links as plain text. */ }
          } else if (match[4] || match[5]) {
            element = document.createElement("strong");
            element.textContent = match[4] || match[5];
          } else if (match[6]) {
            element = document.createElement("code");
            element.textContent = match[6];
          } else if (match[7] || match[8]) {
            element = document.createElement("em");
            element.textContent = match[7] || match[8];
          }

          parent.append(element || document.createTextNode(match[0]));
          last = pattern.lastIndex;
        }

        if (last < text.length) {
          parent.append(document.createTextNode(text.slice(last)));
        }
      };

      for (const line of lines) {
        if (line.trim().startsWith("```")) {
          flushParagraph();
          closeList();

          if (codeLines !== null) {
            const pre = document.createElement("pre");
            const code = document.createElement("code");
            code.textContent = codeLines.join("\n");
            pre.append(code);
            container.append(pre);
            codeLines = null;
          } else {
            codeLines = [];
          }
          continue;
        }

        if (codeLines !== null) {
          codeLines.push(line);
          continue;
        }

        const heading = line.match(/^(#{1,4})\s+(.+)$/);
        const bullet = line.match(/^\s*[-*+]\s+(.+)$/);
        const numbered = line.match(/^\s*\d+[.)]\s+(.+)$/);

        if (heading) {
          flushParagraph();
          closeList();
          const h = document.createElement(`h${Math.min(heading[1].length + 1, 5)}`);
          appendInline(h, heading[2]);
          container.append(h);
        } else if (bullet || numbered) {
          flushParagraph();
          const type = bullet ? "ul" : "ol";
          if (!listElement || listType !== type) {
            closeList();
            listElement = document.createElement(type);
            listType = type;
            container.append(listElement);
          }
          const item = document.createElement("li");
          appendInline(item, (bullet || numbered)[1]);
          listElement.append(item);
        } else if (/^\s*>\s?/.test(line)) {
          flushParagraph();
          closeList();
          const quote = document.createElement("blockquote");
          appendInline(quote, line.replace(/^\s*>\s?/, ""));
          container.append(quote);
        } else if (/^\s*([-*_]\s*){3,}$/.test(line)) {
          flushParagraph();
          closeList();
          container.append(document.createElement("hr"));
        } else if (!line.trim()) {
          flushParagraph();
          closeList();
        } else {
          closeList();
          paragraph.push(line.trim());
        }
      }

      flushParagraph();
      closeList();

      if (codeLines !== null) {
        const pre = document.createElement("pre");
        const code = document.createElement("code");
        code.textContent = codeLines.join("\n");
        pre.append(code);
        container.append(pre);
      }
    };

    const appendMessage = (role, content, sources = []) => {
      document.getElementById("assistant-welcome")?.remove();
      const article = addText(log, "article", `assistant-message assistant-message-${role}`, "");
      addText(article, "div", "assistant-message-avatar", role === "assistant" ? "✦" : (assistantForm.dataset.userInitial || "S"));
      const body = addText(article, "div", "assistant-message-body", "");
      addText(body, "div", "assistant-message-label", role === "assistant" ? "EduBridge assistant" : "You");
      const messageText = addText(body, "div", "assistant-message-text", "");
      if (role === "assistant") {
        renderAssistantMarkdown(messageText, content);
      } else {
        messageText.textContent = content || "";
      }
      if (role === "assistant") appendSourceCards(body, sources);
      log.scrollTop = log.scrollHeight;
    };

    log.querySelectorAll(".assistant-message-assistant .assistant-message-text").forEach((element) => {
      renderAssistantMarkdown(element, element.textContent);
    });

    const showError = (message) => {
      errorBox.textContent = message;
      errorBox.hidden = false;
    };

    const updateHistory = (payload) => {
      if (!conversationId) {
        conversationId = String(payload.conversation_id || "");
        if (conversationId) {
          assistantForm.dataset.conversation = conversationId;
          const nextUrl = new URL(window.location.href);
          nextUrl.searchParams.set("conversation", conversationId);
          window.history.replaceState({}, "", nextUrl);
          let list = document.querySelector(".assistant-history-list");
          if (!list) {
            list = document.createElement("nav");
            list.className = "assistant-history-list";
            list.setAttribute("aria-label", "Recent conversations");
            const panel = document.querySelector(".assistant-history-panel");
            panel.insertBefore(list, document.querySelector(".assistant-history-privacy"));
            document.querySelector(".assistant-history-empty")?.remove();
          }
          list.querySelectorAll(".assistant-history-item").forEach((item) => item.classList.remove("active"));
          const link = document.createElement("a");
          link.className = "assistant-history-item active";
          link.href = `${window.location.pathname}?conversation=${encodeURIComponent(conversationId)}`;
          addText(link, "span", "assistant-history-icon", "◌");
          addText(link, "span", "", payload.title || "New conversation");
          addText(link, "small", "", "Today");
          list.prepend(link);
        }
      }
    };

    input?.addEventListener("input", () => {
      count.textContent = String(input.value.length);
      errorBox.hidden = true;
      errorBox.textContent = "";
      input.style.height = "auto";
      input.style.height = `${Math.min(input.scrollHeight, 160)}px`;
    });

    input?.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        assistantForm.requestSubmit();
      }
    });

    document.querySelectorAll("[data-assistant-question]").forEach((button) => {
      button.addEventListener("click", () => {
        if (!input || input.disabled) return;
        input.value = button.dataset.assistantQuestion || "";
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.focus();
      });
    });

    assistantForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const message = input.value.trim();
      if (!message) {
        showError("Enter a question before sending.");
        input.focus();
        return;
      }
      if (message.length > limit) {
        showError(`Messages can be up to ${limit} characters.`);
        return;
      }
      errorBox.hidden = true;
      errorBox.textContent = "";
      typing.hidden = false;
      log.setAttribute("aria-busy", "true");
      sendButton.disabled = true;
      input.disabled = true;
      log.scrollTop = log.scrollHeight;
      try {
        const response = await fetch(assistantForm.action, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
          body: JSON.stringify({ message, conversation_id: conversationId || null }),
          credentials: "same-origin",
        });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(payload.error || "The assistant could not respond. Please try again.");
        appendMessage("user", message);
        appendMessage("assistant", payload.answer, payload.sources);
        updateHistory(payload);
        input.value = "";
        input.dispatchEvent(new Event("input", { bubbles: true }));
      } catch (error) {
        showError(error.message || "The assistant could not respond. Please try again.");
      } finally {
        typing.hidden = true;
        log.setAttribute("aria-busy", "false");
        sendButton.disabled = false;
        input.disabled = false;
        input.focus();
      }
    });

    log.scrollTop = log.scrollHeight;
  }
});
