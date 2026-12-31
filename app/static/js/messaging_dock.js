(function () {
  "use strict";

  var dock = document.querySelector("[data-message-dock]");
  if (!dock) return;

  var toggle = dock.querySelector("[data-dock-toggle]");
  var panel = dock.querySelector("[data-dock-panel]");
  var refresh = dock.querySelector("[data-dock-refresh]");
  var minimize = dock.querySelector("[data-dock-minimize]");
  var back = dock.querySelector("[data-dock-back]");
  var listView = dock.querySelector("[data-dock-list-view]");
  var chatView = dock.querySelector("[data-dock-chat-view]");
  var list = dock.querySelector("[data-dock-conversations]");
  var listStatus = dock.querySelector("[data-dock-status]");
  var chatStatus = dock.querySelector("[data-dock-chat-status]");
  var history = dock.querySelector("[data-dock-history]");
  var form = dock.querySelector("[data-dock-form]");
  var textarea = form.querySelector("textarea");
  var unreadBadge = dock.querySelector("[data-dock-unread]");
  var title = dock.querySelector("[data-dock-title]");
  var subtitle = dock.querySelector("[data-dock-subtitle]");
  var conversationUrl = dock.dataset.conversationsUrl;
  var activeConversation = null;

  function setStatus(element, message) {
    element.textContent = message || "";
    element.hidden = !message;
  }

  function setUnreadCount(count) {
    var unreadCount = Number(count);
    if (!Number.isFinite(unreadCount) || unreadCount < 1) {
      unreadBadge.hidden = true;
      unreadBadge.textContent = "";
      unreadBadge.removeAttribute("aria-label");
      return;
    }

    var displayCount = unreadCount > 99 ? "99+" : String(unreadCount);
    unreadBadge.textContent = displayCount;
    unreadBadge.setAttribute("aria-label", unreadCount + " unread messages");
    unreadBadge.hidden = false;
  }

  async function requestJson(url, options) {
    var requestOptions = options || {};
    var method = requestOptions.method || "GET";
    var headers = { Accept: "application/json" };
    if (method !== "GET") {
      headers["X-CSRFToken"] = dock.dataset.csrfToken;
    }
    if (requestOptions.body) {
      headers["Content-Type"] = "application/json";
    }

    var response = await fetch(url, {
      method: method,
      credentials: "same-origin",
      headers: headers,
      body: requestOptions.body
    });
    if (response.redirected) {
      throw new Error("Your session may have expired. Sign in again to continue.");
    }
    if (!(response.headers.get("content-type") || "").includes("application/json")) {
      throw new Error("The messaging service returned an unexpected response.");
    }

    var payload;
    try {
      payload = await response.json();
    } catch (_error) {
      throw new Error("The messaging service returned invalid data.");
    }
    if (!response.ok) {
      throw new Error(
        payload.error && payload.error.message
          ? payload.error.message
          : "The messaging request could not be completed."
      );
    }
    return payload;
  }

  function appendConversation(item) {
    var row = document.createElement("li");
    var button = document.createElement("button");
    button.type = "button";
    button.className = "nk-message-conversation";
    button.setAttribute("aria-label", "Open conversation with " + item.participant.full_name);

    var avatar = document.createElement("span");
    avatar.className = "nk-message-conversation-avatar";
    avatar.setAttribute("aria-hidden", "true");
    avatar.textContent = (item.participant.full_name || "N").trim().charAt(0).toUpperCase();

    var copy = document.createElement("span");
    copy.className = "nk-message-conversation-copy";
    var name = document.createElement("span");
    name.className = "nk-message-conversation-name";
    name.textContent = item.participant.full_name;
    var preview = document.createElement("span");
    preview.className = "nk-message-conversation-preview";
    preview.textContent = item.last_message || "Start a conversation";
    copy.append(name, preview);
    button.append(avatar, copy);

    var unreadCount = Number(item.unread_count) || 0;
    if (unreadCount > 0) {
      var unread = document.createElement("span");
      unread.className = "nk-message-conversation-unread";
      unread.textContent = unreadCount > 99 ? "99+" : String(unreadCount);
      unread.setAttribute("aria-label", unreadCount + " unread messages");
      button.append(unread);
    }

    button.addEventListener("click", function () {
      openConversation(item);
    });
    row.append(button);
    list.append(row);
  }

  async function loadConversations() {
    list.replaceChildren();
    setStatus(listStatus, "Loading conversations…");
    try {
      var payload = await requestJson(conversationUrl + "?page=1&per_page=20");
      setUnreadCount(payload.unread_total);
      if (!payload.conversations.length) {
        setStatus(listStatus, "No conversations yet.");
        return;
      }
      setStatus(listStatus, "");
      payload.conversations.forEach(appendConversation);
    } catch (error) {
      setStatus(listStatus, error.message || "Conversations could not be loaded.");
    }
  }

  function formatTime(value) {
    if (!value) return "";
    var date = new Date(value);
    return Number.isNaN(date.getTime())
      ? ""
      : new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" }).format(date);
  }

  function appendMessage(message) {
    var bubble = document.createElement("div");
    bubble.className = "nk-message-bubble" + (message.is_mine ? " is-mine" : "");
    bubble.textContent = message.body;
    bubble.setAttribute(
      "aria-label",
      (message.is_mine ? "You" : activeConversation.participant.full_name) + ": " + message.body
    );
    var time = formatTime(message.sent_at);
    if (time) bubble.title = time;
    history.append(bubble);
  }

  async function loadMessages() {
    if (!activeConversation) return;
    history.replaceChildren();
    setStatus(chatStatus, "Loading messages…");
    try {
      var payload = await requestJson(
        conversationUrl + "/" + activeConversation.id + "/messages?page=1&per_page=50"
      );
      if (!payload.messages.length) {
        setStatus(chatStatus, "No messages in this conversation yet.");
      } else {
        setStatus(chatStatus, "");
        payload.messages.forEach(appendMessage);
        history.scrollTop = history.scrollHeight;
      }
      await loadConversations();
    } catch (error) {
      setStatus(chatStatus, error.message || "Messages could not be loaded.");
    }
  }

  function showConversationList() {
    activeConversation = null;
    listView.hidden = false;
    chatView.hidden = true;
    back.hidden = true;
    title.textContent = "Messages";
    subtitle.textContent = "Private conversations";
    loadConversations();
  }

  function openConversation(item) {
    activeConversation = item;
    listView.hidden = true;
    chatView.hidden = false;
    back.hidden = false;
    title.textContent = item.participant.full_name;
    subtitle.textContent = "Conversation";
    loadMessages();
  }

  function setExpanded(expanded) {
    panel.hidden = !expanded;
    dock.classList.toggle("is-open", expanded);
    toggle.setAttribute("aria-expanded", String(expanded));
    if (expanded) {
      loadConversations();
    }
  }

  toggle.addEventListener("click", function () {
    setExpanded(panel.hidden);
  });
  minimize.addEventListener("click", function () {
    setExpanded(false);
    toggle.focus();
  });
  refresh.addEventListener("click", function () {
    if (activeConversation) {
      loadMessages();
    } else {
      loadConversations();
    }
  });
  back.addEventListener("click", showConversationList);
  dock.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !panel.hidden) {
      setExpanded(false);
      toggle.focus();
    }
  });

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    var body = textarea.value.trim();
    if (!body || !activeConversation) return;

    var sendButton = form.querySelector('button[type="submit"]');
    sendButton.disabled = true;
    setStatus(chatStatus, "Sending message…");
    try {
      var clientMessageId = window.crypto && window.crypto.randomUUID
        ? window.crypto.randomUUID()
        : Date.now().toString(36) + "-" + Math.random().toString(36).slice(2);
      await requestJson(conversationUrl + "/" + activeConversation.id + "/messages", {
        method: "POST",
        body: JSON.stringify({ body: body, client_message_id: clientMessageId })
      });
      textarea.value = "";
      await loadMessages();
    } catch (error) {
      setStatus(chatStatus, error.message || "The message could not be sent.");
    } finally {
      sendButton.disabled = false;
    }
  });

  loadConversations();
})();
