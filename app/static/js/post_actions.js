(function () {
  "use strict";

  var reactionNames = {
    like: "Like",
    celebrate: "Celebrate",
    support: "Support",
    love: "Love",
    insightful: "Insightful",
    funny: "Funny"
  };
  var reactionIcons = {
    like: "👍",
    celebrate: "🎉",
    support: "🫶",
    love: "❤️",
    insightful: "💡",
    funny: "😂"
  };
  var reactionRemoveTemplate = /\/like$/;
  var commentTemplate = /\/0$/;
  var messageTemplate = /\/0\/messages$/;

  function setStatus(element, message, isError) {
    if (!element) return;
    element.textContent = message || "";
    element.classList.toggle("is-error", Boolean(isError));
  }

  function postStatus(root, message, isError) {
    setStatus(root.querySelector("[data-post-action-status]"), message, isError);
  }

  function commentsStatus(root) {
    if (root.closest(".nk-subpage-wrap")) {
      return root.querySelector("[data-discussion-status]") ||
        root.querySelector("[data-comments-status]");
    }
    return root.querySelector("[data-comments-status]") ||
      root.querySelector("[data-discussion-status]");
  }

  function actionRootFor(element) {
    var root = element.closest("[data-post-actions]");
    if (root) return root;
    var discussionComments = element.closest("[data-discussion-comments]");
    var discussionPage = discussionComments && discussionComments.closest(".nk-subpage-wrap");
    return discussionPage && discussionPage.querySelector("[data-post-actions]");
  }

  function errorMessage(response, payload) {
    if (response.redirected) return "Your session may have expired. Refresh the page and try again.";
    if (payload && payload.error && payload.error.message) return payload.error.message;
    return "This action could not be completed. Please try again.";
  }

  async function requestJson(url, options) {
    var response = await fetch(url, options);
    var payload = null;
    var contentType = response.headers.get("content-type") || "";
    if (contentType.indexOf("application/json") !== -1) {
      payload = await response.json();
    }
    if (!response.ok) {
      throw new Error(errorMessage(response, payload));
    }
    if (!payload) {
      throw new Error("The server returned an unexpected response. Please try again.");
    }
    return payload;
  }

  function headers(root, includeJson) {
    var result = {
      Accept: "application/json",
      "X-CSRFToken": root.dataset.csrfToken
    };
    if (includeJson) result["Content-Type"] = "application/json";
    return result;
  }

  function postJson(root, url, method, data) {
    return requestJson(url, {
      method: method,
      credentials: "same-origin",
      headers: headers(root, true),
      body: data === undefined ? undefined : JSON.stringify(data)
    });
  }

  function plural(count, singular, pluralForm) {
    return count + " " + (count === 1 ? singular : pluralForm);
  }

  function normalizeReactionSummary(items) {
    var counts = {};
    (Array.isArray(items) ? items : []).forEach(function (item) {
      var reactionType = item && item.reaction_type;
      var count = Number(item && item.count);
      if (!reactionIcons[reactionType] || !Number.isFinite(count) || count < 1) return;
      counts[reactionType] = (counts[reactionType] || 0) + Math.floor(count);
    });
    return Object.keys(counts)
      .map(function (reactionType) {
        return { reaction_type: reactionType, count: counts[reactionType] };
      })
      .sort(function (first, second) {
        if (first.count !== second.count) return second.count - first.count;
        return first.reaction_type < second.reaction_type ? -1 :
          first.reaction_type > second.reaction_type ? 1 : 0;
      });
  }

  function renderReactionSummary(root, reactionSummary, reactionCount) {
    var summaryItems = normalizeReactionSummary(reactionSummary);
    root.dataset.reactionSummaryState = JSON.stringify(summaryItems);
    var summary = root.querySelector("[data-reaction-summary]");
    if (!summary) return;
    var count = summary.querySelector("[data-reaction-count]");
    summary.querySelectorAll("[data-summary-reaction]").forEach(function (icon) {
      icon.remove();
    });
    summaryItems.slice(0, 3).forEach(function (item) {
      var icon = document.createElement("span");
      icon.className = "nk-reaction-summary-icon";
      icon.dataset.summaryReaction = item.reaction_type;
      icon.title = reactionNames[item.reaction_type];
      icon.setAttribute("aria-hidden", "true");
      icon.textContent = reactionIcons[item.reaction_type];
      summary.insertBefore(icon, count);
    });
    if (count) {
      count.textContent = plural(reactionCount, "reaction", "reactions");
      summary.setAttribute(
        "aria-label",
        plural(reactionCount, "reaction", "reactions")
      );
    }
  }

  function updateReactionSummary(root, post) {
    renderReactionSummary(root, post.reaction_summary, post.reaction_count);
  }

  function optimisticallyAdjustReactionSummary(root, previousType, nextType, reactionCount) {
    var summaryItems;
    try {
      summaryItems = JSON.parse(root.dataset.reactionSummaryState || "[]");
    } catch (error) {
      summaryItems = [];
    }
    var counts = {};
    normalizeReactionSummary(summaryItems).forEach(function (item) {
      counts[item.reaction_type] = item.count;
    });
    if (previousType && previousType !== nextType && counts[previousType]) {
      counts[previousType] -= 1;
      if (counts[previousType] < 1) delete counts[previousType];
    }
    if (nextType && previousType !== nextType) {
      counts[nextType] = (counts[nextType] || 0) + 1;
    }
    renderReactionSummary(
      root,
      Object.keys(counts).map(function (reactionType) {
        return { reaction_type: reactionType, count: counts[reactionType] };
      }),
      reactionCount
    );
  }

  function updateReactionSelection(root, currentReaction) {
    var reactionType = currentReaction || "";
    root.dataset.currentReaction = reactionType;

    var reactionButton = root.querySelector('[data-post-action="toggle-reactions"]');
    var reactionLabel = root.querySelector("[data-reaction-label]");
    var defaultIcon = root.querySelector("[data-default-reaction-icon]");
    var selectedIcon = root.querySelector("[data-current-reaction-icon]");
    if (reactionButton) {
      reactionButton.classList.toggle("is-active", Boolean(reactionType));
      Object.keys(reactionIcons).forEach(function (type) {
        reactionButton.classList.toggle("is-reaction-" + type, reactionType === type);
      });
      reactionButton.setAttribute("aria-pressed", reactionType ? "true" : "false");
      reactionButton.setAttribute(
        "aria-label",
        (reactionNames[reactionType] || "React") + " to this post"
      );
    }
    if (defaultIcon) defaultIcon.hidden = Boolean(reactionType);
    if (selectedIcon) {
      selectedIcon.textContent = reactionIcons[reactionType] || "";
      selectedIcon.hidden = !reactionIcons[reactionType];
    }
    if (reactionLabel) reactionLabel.textContent = reactionNames[reactionType] || "React";

    root.querySelectorAll("[data-reaction-type]").forEach(function (option) {
      var selected = option.dataset.reactionType === reactionType;
      option.classList.toggle("is-selected", selected);
      option.setAttribute("aria-pressed", selected ? "true" : "false");
    });

    var picker = root.querySelector(".nk-reaction-picker");
    var removeReaction = root.querySelector(".nk-reaction-remove");
    if (reactionType && !removeReaction && picker) {
      removeReaction = document.createElement("button");
      removeReaction.type = "button";
      removeReaction.className = "nk-reaction-remove";
      removeReaction.dataset.postAction = "remove-reaction";
      removeReaction.textContent = "Remove reaction";
      picker.appendChild(removeReaction);
    } else if (!reactionType && removeReaction) {
      removeReaction.remove();
    }
  }

  function applyPostSummary(root, post) {
    if (!post) return;
    root.dataset.currentReposted = post.current_reposted ? "true" : "false";

    var commentCount = root.querySelector("[data-comment-count]");
    var repostCount = root.querySelector("[data-repost-count]");
    updateReactionSummary(root, post);
    if (commentCount) commentCount.textContent = plural(post.comment_count, "comment", "comments");
    if (repostCount) repostCount.textContent = plural(post.repost_count, "repost", "reposts");

    var currentReaction = post.current_reaction || "";
    updateReactionSelection(root, currentReaction);

    var repostButton = root.querySelector('[data-post-action="toggle-repost-menu"]');
    if (repostButton) {
      repostButton.classList.toggle("is-active", Boolean(post.current_reposted));
      repostButton.setAttribute("aria-pressed", post.current_reposted ? "true" : "false");
      var repostLabel = repostButton.querySelector("[data-repost-label]");
      if (repostLabel) repostLabel.textContent = post.current_reposted ? "Reposted" : "Repost";
    }
    updateRepostMenu(root, Boolean(post.current_reposted));
  }

  function updateRepostMenu(root, isReposted) {
    var menu = root.querySelector(".nk-repost-menu");
    if (!menu) return;
    menu.replaceChildren();
    if (isReposted) {
      addMenuButton(menu, "remove-repost", "Remove repost");
    } else {
      addMenuButton(menu, "repost-now", "Repost");
      addMenuButton(menu, "open-repost-composer", "Repost with your thoughts");
    }
  }

  function addMenuButton(menu, action, label) {
    var button = document.createElement("button");
    button.type = "button";
    button.dataset.postAction = action;
    button.textContent = label;
    menu.appendChild(button);
  }

  function closePopovers(root) {
    root.querySelectorAll(".nk-post-action-popover:not([hidden])").forEach(function (popover) {
      popover.hidden = true;
    });
    root.querySelectorAll(".nk-post-action-item[data-reaction-hover]").forEach(function (item) {
      delete item.dataset.reactionHover;
    });
    root.querySelectorAll(
      '[data-post-action="toggle-reactions"], [data-post-action="toggle-repost-menu"]'
    ).forEach(function (button) {
      button.setAttribute("aria-expanded", "false");
    });
  }

  function closeReactionPicker(root) {
    var picker = root.querySelector(".nk-reaction-picker");
    if (picker) picker.hidden = true;
    var button = root.querySelector('[data-post-action="toggle-reactions"]');
    if (button) button.setAttribute("aria-expanded", "false");
    root.querySelectorAll(".nk-post-action-item[data-reaction-hover]").forEach(function (item) {
      delete item.dataset.reactionHover;
    });
  }

  function openReactionPicker(root) {
    var picker = root.querySelector(".nk-reaction-picker");
    var button = root.querySelector('[data-post-action="toggle-reactions"]');
    if (!picker || !button) return;
    closePopovers(root);
    picker.hidden = false;
    button.setAttribute("aria-expanded", "true");
  }

  function togglePanel(button, panel) {
    if (!panel) return false;
    var opening = panel.hidden;
    panel.hidden = !opening;
    button.setAttribute("aria-expanded", opening ? "true" : "false");
    return opening;
  }

  function setBusy(root, busy) {
    root.dataset.busy = busy ? "true" : "false";
    root.querySelectorAll("[data-post-action], [data-reaction-type]").forEach(function (button) {
      if (button.dataset.initiallyDisabled === undefined) {
        button.dataset.initiallyDisabled = button.disabled ? "true" : "false";
      }
      button.disabled = busy || button.dataset.initiallyDisabled === "true";
    });
  }

  async function mutate(root, button, url, method, data, successMessage) {
    if (root.dataset.busy === "true") return null;
    setBusy(root, true);
    postStatus(root, "", false);
    try {
      var payload = await postJson(root, url, method, data);
      applyPostSummary(root, payload.post);
      postStatus(root, successMessage, false);
      return payload;
    } catch (error) {
      postStatus(root, error.message, true);
      return null;
    } finally {
      setBusy(root, false);
      if (button && button.isConnected) button.focus();
    }
  }

  async function changeReaction(root, button, reactionType) {
    if (root.dataset.busy === "true") return;
    var currentType = root.dataset.currentReaction || "";
    var nextType = currentType === reactionType ? "" : reactionType;
    var countElement = root.querySelector("[data-reaction-count]");
    var countMatch = countElement && countElement.textContent.match(/\d+/);
    var previousCount = countMatch ? Number(countMatch[0]) : 0;
    var previousSummary;
    try {
      previousSummary = JSON.parse(root.dataset.reactionSummaryState || "[]");
    } catch (error) {
      previousSummary = [];
    }
    var nextCount = Math.max(
      0,
      previousCount + (currentType ? (nextType ? 0 : -1) : (nextType ? 1 : 0))
    );

    updateReactionSelection(root, nextType);
    optimisticallyAdjustReactionSummary(root, currentType, nextType, nextCount);

    var url = root.dataset.reactionUrl;
    var method = "POST";
    var data = { reaction_type: nextType };
    var successMessage = nextType
      ? reactionNames[nextType] + " reaction added."
      : "Reaction removed.";
    if (!nextType) {
      url = root.dataset.reactionRemoveTemplate.replace(
        reactionRemoveTemplate,
        "/" + encodeURIComponent(currentType)
      );
      method = "DELETE";
      data = undefined;
    }
    var reactionButton = root.querySelector('[data-post-action="toggle-reactions"]');
    var result = await mutate(root, reactionButton || button, url, method, data, successMessage);
    if (!result) {
      updateReactionSelection(root, currentType);
      renderReactionSummary(
        root,
        previousSummary,
        previousCount
      );
    }
  }

  function commentApiUrl(root, commentId, templateName) {
    return root.dataset[templateName].replace(commentTemplate, "/" + encodeURIComponent(commentId));
  }

  function formatDate(value) {
    if (!value) return "";
    var date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    return new Intl.DateTimeFormat(undefined, {
      dateStyle: "medium",
      timeStyle: "short"
    }).format(date);
  }

  function renderComment(root, comment) {
    var item = document.createElement("article");
    item.className = "nk-post-comment";
    item.dataset.commentId = String(comment.id);

    var header = document.createElement("div");
    header.className = "nk-post-comment-header";
    var author = document.createElement("strong");
    author.className = "nk-post-comment-author";
    author.textContent = comment.author.full_name;
    var time = document.createElement("time");
    time.className = "nk-post-comment-date";
    time.textContent = formatDate(comment.created_at);
    if (comment.created_at) time.dateTime = comment.created_at;
    header.append(author, time);
    if (comment.edited) {
      var edited = document.createElement("small");
      edited.dataset.commentEdited = "";
      edited.className = "nk-post-comment-date";
      edited.textContent = "Edited";
      header.appendChild(edited);
    }

    var content = document.createElement("p");
    content.className = "nk-post-comment-content";
    content.dataset.commentContent = "";
    content.textContent = comment.content;
    item.append(header, content);

    var currentUserId = Number(root.dataset.currentUserId);
    if (comment.author.id === currentUserId && comment.content !== "[This comment was removed.]") {
      var actions = document.createElement("div");
      actions.className = "nk-post-comment-actions";
      var editButton = document.createElement("button");
      editButton.type = "button";
      editButton.dataset.commentAction = "edit";
      editButton.textContent = "Edit";
      var deleteButton = document.createElement("button");
      deleteButton.type = "button";
      deleteButton.dataset.commentAction = "delete";
      deleteButton.textContent = "Delete";
      actions.append(editButton, deleteButton);
      item.appendChild(actions);
    }
    return item;
  }

  async function loadComments(root, panel, append) {
    var list = panel.querySelector("[data-comments-list]");
    var empty = panel.querySelector("[data-comments-empty]");
    var status = commentsStatus(root);
    var loadButton = panel.querySelector('[data-post-action="load-more-comments"]');
    var page = append ? Number(panel.dataset.commentsPage || "1") + 1 : 1;
    if (!append) {
      list.replaceChildren();
      panel.dataset.commentsPage = "0";
      if (empty) empty.hidden = true;
      if (loadButton) loadButton.hidden = true;
    }
    if (loadButton) loadButton.disabled = true;
    setStatus(status, "Loading comments…", false);
    try {
      var url = new URL(root.dataset.commentsUrl, window.location.origin);
      url.searchParams.set("page", String(page));
      url.searchParams.set("per_page", "5");
      var payload = await requestJson(url.href, {
        credentials: "same-origin",
        headers: { Accept: "application/json" }
      });
      payload.comments.forEach(function (comment) {
        list.appendChild(renderComment(root, comment));
      });
      panel.dataset.commentsPage = String(page);
      if (empty) empty.hidden = payload.comments.length > 0 || page > 1;
      if (loadButton) loadButton.hidden = page >= payload.pagination.pages;
      setStatus(status, "", false);
    } catch (error) {
      setStatus(status, error.message, true);
      if (!append) panel.dataset.commentsLoaded = "false";
    } finally {
      if (loadButton) loadButton.disabled = false;
    }
  }

  async function searchRecipients(root, dialog, query) {
    var results = dialog.querySelector("[data-recipient-results]");
    var status = dialog.querySelector("[data-share-status]");
    if (dialog._recipientController) dialog._recipientController.abort();
    dialog._recipientController = new AbortController();
    if (query.trim().length < 2) {
      results.replaceChildren();
      setStatus(status, query.trim() ? "Enter at least two characters." : "", false);
      return;
    }
    setStatus(status, "Searching members…", false);
    var url = new URL(root.dataset.peopleSearchUrl, window.location.origin);
    url.searchParams.set("q", query.trim());
    url.searchParams.set("per_page", "6");
    try {
      var response = await fetch(url.href, {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
        signal: dialog._recipientController.signal
      });
      var payload = response.headers.get("content-type") &&
        response.headers.get("content-type").indexOf("application/json") !== -1
        ? await response.json()
        : null;
      if (!response.ok || !payload) throw new Error(errorMessage(response, payload));
      results.replaceChildren();
      payload.people.forEach(function (person) {
        var option = document.createElement("button");
        option.type = "button";
        option.setAttribute("role", "option");
        option.dataset.recipientId = String(person.id);
        option.dataset.recipientName = person.full_name;
        var name = document.createElement("span");
        name.textContent = person.full_name;
        option.appendChild(name);
        if (person.headline) {
          var headline = document.createElement("small");
          headline.textContent = person.headline;
          option.appendChild(headline);
        }
        results.appendChild(option);
      });
      setStatus(
        status,
        payload.people.length ? "" : "No public professional profiles match that name.",
        false
      );
    } catch (error) {
      if (error.name !== "AbortError") setStatus(status, error.message, true);
    }
  }

  function openShare(root) {
    var dialog = root.querySelector("[data-share-dialog]");
    if (!dialog) return;
    dialog.showModal();
    var input = dialog.querySelector("[data-recipient-search]");
    if (input) input.focus();
  }

  document.addEventListener("click", function (event) {
    var root = actionRootFor(event.target);
    if (!root) {
      document.querySelectorAll("[data-post-actions]").forEach(closePopovers);
      return;
    }

    var button = event.target.closest("[data-post-action], [data-reaction-type], [data-comment-action]");
    if (!button) return;
    var action = button.dataset.postAction;
    var picker = root.querySelector(".nk-reaction-picker");
    var repostMenu = root.querySelector(".nk-repost-menu");
    var commentsPanel = root.querySelector("[data-comments-panel]");
    var repostComposer = root.querySelector("[data-repost-composer]");

    if (button.dataset.reactionType) {
      event.preventDefault();
      if (root.dataset.busy === "true") return;
      var selectedType = button.dataset.reactionType;
      closePopovers(root);
      changeReaction(root, button, selectedType);
      return;
    }

    if (button.dataset.commentAction === "edit") {
      event.preventDefault();
      startCommentEdit(root, button.closest("[data-comment-id]"));
      return;
    }
    if (button.dataset.commentAction === "delete") {
      event.preventDefault();
      deleteComment(root, button.closest("[data-comment-id]"), button);
      return;
    }

    if (action === "toggle-reactions") {
      event.preventDefault();
      var item = button.closest(".nk-post-action-item");
      if (item && item.dataset.reactionHover === "true" && !picker.hidden) {
        button.setAttribute("aria-expanded", "true");
        return;
      }
      if (picker.hidden) {
        openReactionPicker(root);
      } else {
        closeReactionPicker(root);
      }
    } else if (action === "remove-reaction") {
      event.preventDefault();
      var reactionToRemove = root.dataset.currentReaction;
      if (!reactionToRemove) return;
      closePopovers(root);
      changeReaction(root, button, reactionToRemove);
    } else if (action === "toggle-comments") {
      event.preventDefault();
      var openingComments = togglePanel(button, commentsPanel);
      if (openingComments && commentsPanel.dataset.commentsLoaded !== "true") {
        commentsPanel.dataset.commentsLoaded = "true";
        loadComments(root, commentsPanel, false);
      }
    } else if (action === "focus-discussion-comment") {
      event.preventDefault();
      var discussionCommentForm = document.getElementById("discussion-comment-form");
      if (discussionCommentForm) {
        discussionCommentForm.scrollIntoView({ behavior: "smooth", block: "center" });
        var discussionCommentInput = discussionCommentForm.querySelector("textarea");
        if (discussionCommentInput) discussionCommentInput.focus();
      }
    } else if (action === "load-more-comments") {
      event.preventDefault();
      loadComments(root, commentsPanel, true);
    } else if (action === "toggle-repost-menu") {
      event.preventDefault();
      var openingMenu = repostMenu.hidden;
      closePopovers(root);
      repostMenu.hidden = !openingMenu;
      button.setAttribute("aria-expanded", openingMenu ? "true" : "false");
    } else if (action === "repost-now") {
      event.preventDefault();
      closePopovers(root);
      mutate(root, button, root.dataset.repostUrl, "POST", { comment: "" }, "Post reposted.");
    } else if (action === "open-repost-composer") {
      event.preventDefault();
      closePopovers(root);
      if (repostComposer) {
        repostComposer.hidden = false;
        var note = repostComposer.querySelector("textarea");
        if (note) note.focus();
      }
    } else if (action === "close-repost-composer") {
      event.preventDefault();
      if (repostComposer) repostComposer.hidden = true;
    } else if (action === "remove-repost") {
      event.preventDefault();
      closePopovers(root);
      mutate(root, button, root.dataset.repostRemoveUrl, "DELETE", undefined, "Repost removed.");
    } else if (action === "open-share") {
      event.preventDefault();
      openShare(root);
    } else if (action === "close-share") {
      event.preventDefault();
      var dialog = button.closest("dialog");
      if (dialog) dialog.close();
    } else if (button.dataset.recipientId) {
      event.preventDefault();
      selectRecipient(root, button);
    }
  });

  function selectRecipient(root, button) {
    var dialog = button.closest("[data-share-dialog]");
    var selected = dialog.querySelector("[data-selected-recipient]");
    var submit = dialog.querySelector("[data-share-submit]");
    var input = dialog.querySelector("[data-recipient-search]");
    dialog.dataset.recipientId = button.dataset.recipientId;
    dialog.dataset.recipientName = button.dataset.recipientName;
    selected.textContent = "Sending to " + button.dataset.recipientName;
    selected.hidden = false;
    submit.disabled = false;
    input.value = button.dataset.recipientName;
    dialog.querySelector("[data-recipient-results]").replaceChildren();
    setStatus(dialog.querySelector("[data-share-status]"), "", false);
  }

  function startCommentEdit(root, commentElement) {
    if (!commentElement || commentElement.querySelector(".nk-comment-edit-form")) return;
    var content = commentElement.querySelector("[data-comment-content]");
    var original = content.textContent;
    content.hidden = true;
    var form = document.createElement("form");
    form.className = "nk-comment-edit-form nk-post-comment-form";
    var textarea = document.createElement("textarea");
    textarea.name = "content";
    textarea.maxLength = 3000;
    textarea.required = true;
    textarea.value = original;
    var actions = document.createElement("div");
    actions.className = "nk-repost-composer-actions";
    var cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "nk-post-secondary-button";
    cancel.dataset.commentAction = "cancel-edit";
    cancel.textContent = "Cancel";
    var save = document.createElement("button");
    save.type = "submit";
    save.className = "nk-comment-submit";
    save.textContent = "Save";
    actions.append(cancel, save);
    form.append(textarea, actions);
    commentElement.appendChild(form);
    textarea.focus();

    form.addEventListener("submit", async function (event) {
      event.preventDefault();
      if (!form.reportValidity()) return;
      save.disabled = true;
      var status = commentsStatus(root);
      setStatus(status, "", false);
      try {
        var payload = await postJson(
          root,
          commentApiUrl(root, commentElement.dataset.commentId, "commentUpdateTemplate"),
          "PATCH",
          { content: textarea.value }
        );
        content.textContent = payload.comment.content;
        content.hidden = false;
        form.remove();
        if (payload.comment.edited && !commentElement.querySelector("[data-comment-edited]")) {
          var edited = document.createElement("small");
          edited.dataset.commentEdited = "";
          edited.className = "nk-post-comment-date";
          edited.textContent = "Edited";
          commentElement.querySelector(".nk-post-comment-header").appendChild(edited);
        }
      } catch (error) {
        setStatus(commentsStatus(root), error.message, true);
        save.disabled = false;
      }
    });
  }

  async function deleteComment(root, commentElement, button) {
    if (!commentElement || !window.confirm("Delete this comment?")) return;
    button.disabled = true;
    var status = commentsStatus(root);
    var discussionList = commentElement.closest("[data-discussion-list]");
    setStatus(status, "", false);
    try {
      var payload = await postJson(
        root,
        commentApiUrl(root, commentElement.dataset.commentId, "commentDeleteTemplate"),
        "DELETE"
      );
      if (payload.post) applyPostSummary(root, payload.post);
      commentElement.remove();
      if (discussionList) {
        var discussionPage = discussionList.closest("[data-discussion-comments]");
        var discussionEmpty = discussionPage.querySelector("[data-discussion-empty]");
        if (discussionEmpty) {
          discussionEmpty.hidden = Boolean(discussionList.querySelector("[data-comment-id]"));
        }
      }
      var list = root.querySelector("[data-comments-list]");
      var empty = root.querySelector("[data-comments-empty]");
      if (empty && list && list.children.length === 0) empty.hidden = false;
    } catch (error) {
      button.disabled = false;
      setStatus(status, error.message, true);
    }
  }

  document.addEventListener("click", function (event) {
    var button = event.target.closest('[data-comment-action="cancel-edit"]');
    if (!button) return;
    var comment = button.closest("[data-comment-id]");
    var form = button.closest(".nk-comment-edit-form");
    var content = comment && comment.querySelector("[data-comment-content]");
    if (form) form.remove();
    if (content) content.hidden = false;
  });

  document.addEventListener("submit", async function (event) {
    var root = actionRootFor(event.target);
    if (!root) return;
    var form = event.target;

    if (form.matches("[data-comment-form]")) {
      event.preventDefault();
      if (root.dataset.busy === "true" || !form.reportValidity()) return;
      var submit = form.querySelector('button[type="submit"]');
      var textarea = form.querySelector("textarea[name=content]");
      if (submit) submit.disabled = true;
      var panel = form.closest("[data-comments-panel]");
      setStatus(commentsStatus(root), "", false);
      try {
        var payload = await postJson(
          root,
          root.dataset.commentsUrl,
          "POST",
          { content: textarea.value }
        );
        applyPostSummary(root, payload.post);
        panel.querySelector("[data-comments-list]").appendChild(renderComment(root, payload.comment));
        panel.querySelector("[data-comments-empty]").hidden = true;
        panel.dataset.commentsLoaded = "true";
        textarea.value = "";
        setStatus(commentsStatus(root), "Comment posted.", false);
      } catch (error) {
        setStatus(commentsStatus(root), error.message, true);
      } finally {
        if (submit) submit.disabled = false;
      }
    } else if (form.matches("[data-repost-form]")) {
      event.preventDefault();
      if (root.dataset.busy === "true") return;
      var repostButton = form.querySelector('button[type="submit"]');
      var note = form.querySelector("textarea[name=comment]");
      if (repostButton) repostButton.disabled = true;
      var payload = await mutate(
        root,
        repostButton,
        root.dataset.repostUrl,
        "POST",
        { comment: note.value },
        "Post reposted."
      );
      if (payload) {
        form.closest("[data-repost-composer]").hidden = true;
        form.reset();
      }
      if (repostButton) repostButton.disabled = false;
    } else if (form.matches("[data-share-form]")) {
      event.preventDefault();
      sendPost(root, form);
    }
  });

  async function sendPost(root, form) {
    var dialog = form.closest("[data-share-dialog]");
    var status = dialog.querySelector("[data-share-status]");
    var submit = dialog.querySelector("[data-share-submit]");
    var recipientId = Number(dialog.dataset.recipientId);
    var recipientName = dialog.dataset.recipientName || "member";
    if (!recipientId) {
      setStatus(status, "Choose a Nkabom member first.", true);
      return;
    }
    if (submit) submit.disabled = true;
    setStatus(status, "Sending post…", false);
    try {
      var conversationPayload = await postJson(
        root,
        root.dataset.conversationUrl,
        "POST",
        { participant_id: recipientId }
      );
      var note = form.querySelector("textarea[name=note]").value.trim();
      var postLink = new URL(root.dataset.discussionUrl, window.location.origin).href;
      var message = (note ? note + "\n\n" : "") +
        "Shared a post by " + root.dataset.authorName + ": " + postLink;
      var messageUrl = root.dataset.messageUrlTemplate.replace(
        messageTemplate,
        "/" + encodeURIComponent(conversationPayload.conversation.id) + "/messages"
      );
      var messageFingerprint = conversationPayload.conversation.id + ":" + message;
      if (dialog.dataset.messageFingerprint !== messageFingerprint) {
        dialog.dataset.messageFingerprint = messageFingerprint;
        dialog.dataset.clientMessageId = window.crypto && window.crypto.randomUUID
          ? window.crypto.randomUUID()
          : "post-share-" + Date.now() + "-" + Math.random().toString(36).slice(2);
      }
      await postJson(
        root,
        messageUrl,
        "POST",
        { body: message, client_message_id: dialog.dataset.clientMessageId }
      );
      dialog.close();
      form.reset();
      delete dialog.dataset.recipientId;
      delete dialog.dataset.recipientName;
      delete dialog.dataset.messageFingerprint;
      delete dialog.dataset.clientMessageId;
      dialog.querySelector("[data-selected-recipient]").hidden = true;
      setStatus(status, "", false);
      postStatus(root, "Post sent to " + recipientName + ".", false);
    } catch (error) {
      setStatus(status, error.message, true);
      if (submit) submit.disabled = false;
    }
  }

  document.addEventListener("input", function (event) {
    var input = event.target.closest("[data-recipient-search]");
    if (!input) return;
    var dialog = input.closest("[data-share-dialog]");
    var root = input.closest("[data-post-actions]");
    delete dialog.dataset.recipientId;
    delete dialog.dataset.recipientName;
    dialog.querySelector("[data-selected-recipient]").hidden = true;
    dialog.querySelector("[data-share-submit]").disabled = true;
    if (dialog._recipientTimer) window.clearTimeout(dialog._recipientTimer);
    dialog._recipientTimer = window.setTimeout(function () {
      searchRecipients(root, dialog, input.value);
    }, 250);
  });

  document.addEventListener("pointerover", function (event) {
    if (event.pointerType === "touch" || !event.target.closest) return;
    var item = event.target.closest(".nk-post-action-item");
    if (!item || (event.relatedTarget && item.contains(event.relatedTarget))) return;
    var root = actionRootFor(item);
    if (!root || !item.querySelector('[data-post-action="toggle-reactions"]')) return;
    openReactionPicker(root);
    item.dataset.reactionHover = "true";
  });

  document.addEventListener("pointerout", function (event) {
    if (event.pointerType === "touch" || !event.target.closest) return;
    var item = event.target.closest(".nk-post-action-item");
    if (!item || (event.relatedTarget && item.contains(event.relatedTarget))) return;
    var root = actionRootFor(item);
    if (!root || !item.querySelector('[data-post-action="toggle-reactions"]')) return;
    var picker = item.querySelector(".nk-reaction-picker");
    if (picker && picker.contains(document.activeElement)) return;
    closeReactionPicker(root);
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") return;
    var activeElement = document.activeElement;
    document.querySelectorAll("[data-post-actions]").forEach(function (root) {
      var picker = root.querySelector(".nk-reaction-picker");
      var restoreReactionFocus = picker && picker.contains(activeElement);
      closePopovers(root);
      if (restoreReactionFocus) {
        var reactionButton = root.querySelector('[data-post-action="toggle-reactions"]');
        if (reactionButton) reactionButton.focus();
      }
    });
  });

  document.addEventListener("click", function (event) {
    var root = actionRootFor(event.target);
    if (!root) {
      document.querySelectorAll("[data-post-actions]").forEach(closePopovers);
      return;
    }
    var picker = root.querySelector(".nk-reaction-picker");
    if (
      picker &&
      !picker.contains(event.target) &&
      !event.target.closest('[data-post-action="toggle-reactions"]')
    ) {
      closeReactionPicker(root);
    }
  });
})();
