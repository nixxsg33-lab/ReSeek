(() => {
  const chatMessages = document.getElementById('chat-messages');
  const form = document.querySelector('.chat-compose');
  const textarea = document.getElementById('chat-body');
  const newlineButton = document.querySelector('.chat-newline');
  const scrollLatestButton = document.getElementById('chat-scroll-latest');
  const unreadCountElement = document.getElementById('chat-new-count');
  const pollStatus = document.getElementById('chat-poll-status');
  const replyPreview = document.getElementById('chat-reply-preview');
  const replyPreviewQuote = document.getElementById('chat-reply-preview-quote');
  const replyPreviewSender = document.getElementById('chat-reply-preview-sender');
  const replyPreviewBody = document.getElementById('chat-reply-preview-body');
  const replyToInput = document.getElementById('chat-reply-to-id');
  const pinnedBar = document.getElementById('chat-pinned-bar');
  const pinnedList = document.getElementById('chat-pinned-list');

  if (!chatMessages || !pollStatus) {
    return;
  }

  const sendButton = form && form.querySelector('.chat-send');
  const sendError = document.getElementById('chat-send-error');
  const currentUserId = Number(chatMessages.dataset.currentUserId);
  const messagesUrl = chatMessages.dataset.messagesUrl;
  const actionsUrlPrefix = chatMessages.dataset.actionsUrlPrefix;
  const otherUsername = chatMessages.dataset.otherUsername || 'User';
  let lastMessageId = Number(chatMessages.dataset.lastMessageId) || 0;
  let changeCursor = chatMessages.dataset.changeCursor || new Date().toISOString();
  let unreadCount = 0;
  let pollInFlight = false;
  let sending = 0;
  let sendQueue = Promise.resolve();
  let pollingStopped = chatMessages.dataset.blocked === 'true';
  const pendingMessages = [];

  function isAtBottom() {
    return chatMessages.scrollHeight - chatMessages.clientHeight - chatMessages.scrollTop < 40;
  }

  function updateUnreadButton() {
    unreadCountElement.textContent = String(unreadCount);
    scrollLatestButton.hidden = unreadCount === 0;
    if (unreadCount > 0) {
      scrollLatestButton.setAttribute(
        'aria-label',
        `${unreadCount} new messages. Jump to newest message`,
      );
    } else {
      scrollLatestButton.setAttribute('aria-label', 'Jump to newest message');
    }
  }

  function scrollToNewest() {
    chatMessages.scrollTop = chatMessages.scrollHeight;
    unreadCount = 0;
    updateUnreadButton();
  }

  const dayFormatter = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  });

  function localDay(value) {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) {
      return '';
    }
    const parts = Object.fromEntries(
      dayFormatter.formatToParts(date).map((part) => [part.type, part.value]),
    );
    return `${parts.year}-${parts.month}-${parts.day}`;
  }

  function dayLabel(day) {
    const today = localDay(new Date());
    const [year, month, date] = day.split('-').map(Number);
    const previousDay = new Date(Date.UTC(year, month - 1, date - 1));
    const yesterday = [
      previousDay.getUTCFullYear(),
      String(previousDay.getUTCMonth() + 1).padStart(2, '0'),
      String(previousDay.getUTCDate()).padStart(2, '0'),
    ].join('-');
    if (day === today) {
      return 'Today';
    }
    if (day === yesterday) {
      return 'Yesterday';
    }
    return new Intl.DateTimeFormat('en-GB', {
      timeZone: 'UTC',
      day: 'numeric',
      month: 'short',
      year: 'numeric',
    }).format(new Date(`${day}T00:00:00Z`));
  }

  function formatTime(value) {
    return new Intl.DateTimeFormat('en-IN', {
      timeZone: 'Asia/Kolkata',
      hour: 'numeric',
      minute: '2-digit',
    }).format(new Date(value));
  }

  function lastGroup() {
    const groups = chatMessages.querySelectorAll('.chat-message-group');
    return groups.length ? groups[groups.length - 1] : null;
  }

  function makeGroup(senderId, day) {
    const previousGroup = lastGroup();
    if (!previousGroup || previousGroup.dataset.day !== day) {
      const divider = document.createElement('div');
      divider.className = 'chat-date-divider';
      divider.dataset.day = day;
      divider.textContent = dayLabel(day);
      chatMessages.appendChild(divider);
    }
    const group = document.createElement('div');
    group.className = `chat-message-group ${senderId === currentUserId ? 'mine' : 'theirs'}`;
    group.dataset.senderId = String(senderId);
    group.dataset.day = day;
    chatMessages.appendChild(group);
    return group;
  }

  function addTick(meta, messageId, readAt) {
    const tick = document.createElement('span');
    tick.className = `chat-message-ticks${readAt ? ' is-read' : ''}`;
    tick.dataset.messageTicks = String(messageId);
    tick.setAttribute('aria-label', readAt ? 'Read' : 'Sent');
    tick.textContent = readAt ? '✓✓' : '✓';
    meta.appendChild(tick);
    return tick;
  }

  function createActionButton(label, action, messageId, className) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.dataset.messageAction = action;
    button.dataset.messageId = String(messageId);
    if (className) {
      button.className = className;
    }
    return button;
  }

  function createMessageActionRow(message) {
    const row = document.createElement('div');
    row.className = 'chat-message-action-row';
    const reply = createActionButton('↶', 'reply', message.id, 'chat-reply-button');
    reply.setAttribute('aria-label', 'Reply');
    row.appendChild(reply);

    const details = document.createElement('details');
    details.className = 'chat-message-menu';
    const summary = document.createElement('summary');
    summary.setAttribute('aria-label', 'Message options');
    summary.textContent = '⋮';
    details.appendChild(summary);

    const dropdown = document.createElement('div');
    dropdown.className = 'chat-message-menu-dropdown';
    dropdown.appendChild(createActionButton('Reply', 'reply', message.id));
    const pin = createActionButton(
      message.pinned ? 'Unpin' : 'Pin',
      message.pinned ? 'unpin' : 'pin',
      message.id,
      'chat-pin-action',
    );
    dropdown.appendChild(pin);
    dropdown.appendChild(createActionButton('Delete for me', 'delete_for_me', message.id));
    if (Number(message.sender_id) === currentUserId) {
      dropdown.appendChild(createActionButton('Unsend', 'unsend', message.id));
    }
    details.appendChild(dropdown);
    row.appendChild(details);
    return row;
  }

  function createEditButton(messageId) {
    const button = createActionButton('✎', 'edit', messageId, 'chat-edit-button');
    button.setAttribute('aria-label', 'Edit message');
    return button;
  }

  function setReplyQuote(entry, reply) {
    let quote = entry.querySelector('.chat-message-quote');
    if (!reply) {
      if (quote) {
        quote.remove();
      }
      return;
    }
    if (!quote) {
      quote = document.createElement('button');
      quote.type = 'button';
      quote.className = 'chat-message-quote';
      const sender = document.createElement('strong');
      const body = document.createElement('span');
      quote.append(sender, body);
      entry.insertBefore(quote, entry.querySelector('.chat-bubble'));
    }
    quote.dataset.quoteTarget = String(reply.id);
    quote.querySelector('strong').textContent = reply.sender;
    quote.querySelector('span').textContent = reply.body;
  }

  function decorateMessageEntry(entry, message) {
    entry.dataset.messageEntry = String(message.id);
    entry.dataset.senderId = String(message.sender_id);
    entry.dataset.createdAt = message.created_at;
    entry.dataset.unsent = message.unsent ? 'true' : 'false';
    if (!entry.querySelector('.chat-message-action-row')) {
      entry.insertBefore(
        createMessageActionRow(message),
        entry.firstChild,
      );
    }
    setReplyQuote(entry, message.reply_to);
    const pinAction = entry.querySelector('.chat-pin-action');
    if (pinAction) {
      pinAction.dataset.messageAction = message.pinned ? 'unpin' : 'pin';
      pinAction.textContent = message.pinned ? 'Unpin' : 'Pin';
    }
    const meta = entry.querySelector('.chat-message-meta');
    let edited = meta.querySelector('.chat-edited-label');
    if (message.edited && !message.unsent) {
      if (!edited) {
        edited = document.createElement('small');
        edited.className = 'chat-edited-label';
        meta.appendChild(edited);
      }
      edited.textContent = 'Edited';
    } else if (edited) {
      edited.remove();
    }
    let editButton = entry.querySelector('.chat-edit-button');
    const canEdit = (
      Number(message.sender_id) === currentUserId &&
      !message.unsent &&
      message.can_edit &&
      Date.now() <= Date.parse(message.created_at) + 15 * 60 * 1000
    );
    if (canEdit) {
      if (!editButton) {
        editButton = createEditButton(message.id);
        entry.appendChild(editButton);
      }
      const expiresIn = Date.parse(message.created_at) + 15 * 60 * 1000 - Date.now();
      window.setTimeout(() => {
        if (editButton && editButton.isConnected) {
          editButton.remove();
        }
      }, Math.max(0, expiresIn));
    } else if (editButton) {
      editButton.remove();
    }
    const unsendButton = Array.from(
      entry.querySelectorAll('[data-message-action="unsend"]'),
    )[0];
    if (Number(message.sender_id) === currentUserId && !unsendButton) {
      entry.querySelector('.chat-message-menu-dropdown').appendChild(
        createActionButton('Unsend', 'unsend', message.id),
      );
    }
  }

  function renderPinnedMessages(messages) {
    if (!pinnedBar || !pinnedList) {
      return;
    }
    pinnedList.textContent = '';
    for (const message of messages) {
      const item = document.createElement('div');
      item.className = 'chat-pinned-item';
      const quote = document.createElement('button');
      quote.type = 'button';
      quote.className = 'chat-pinned-quote';
      quote.dataset.quoteTarget = String(message.id);
      quote.textContent = message.body;
      const unpin = createActionButton(
        '×',
        'unpin',
        message.id,
        'chat-pinned-unpin',
      );
      unpin.setAttribute('aria-label', 'Unpin message');
      item.append(quote, unpin);
      pinnedList.appendChild(item);
    }
    pinnedBar.hidden = messages.length === 0;
  }

  function scrollToQuote(messageId) {
    const original = document.getElementById(`chat-message-${messageId}`);
    if (!original) {
      return;
    }
    original.scrollIntoView({ behavior: 'smooth', block: 'center' });
    original.classList.add('chat-quote-highlight');
    window.setTimeout(() => original.classList.remove('chat-quote-highlight'), 1200);
  }

  function setReplyTo(entry) {
    if (!replyPreview || !replyToInput) {
      return;
    }
    const id = entry.dataset.messageEntry;
    const bubble = entry.querySelector('.chat-bubble');
    const senderId = Number(entry.dataset.senderId);
    const unsent = entry.dataset.unsent === 'true';
    replyToInput.value = id;
    replyPreviewSender.textContent = senderId === currentUserId ? 'You' : otherUsername;
    replyPreviewBody.textContent = unsent ? 'Message unsent' : bubble.textContent;
    replyPreviewQuote.dataset.quoteTarget = id;
    replyPreview.hidden = false;
    if (textarea) {
      textarea.focus();
    }
  }

  function clearReply() {
    if (replyPreview && replyToInput) {
      replyPreview.hidden = true;
      replyToInput.value = '';
      replyPreviewSender.textContent = '';
      replyPreviewBody.textContent = '';
      delete replyPreviewQuote.dataset.quoteTarget;
    }
  }

  clearReply();

  // Touch screens: tap a message to show its buttons.
  chatMessages.addEventListener('click', (event) => {
    if (event.target.closest('.chat-message-action-row, .chat-edit-button')) {
      return;
    }
    const bubble = event.target.closest('.chat-bubble');
    const entry = bubble && bubble.closest('.chat-message-entry');
    chatMessages.querySelectorAll('.chat-message-entry.actions-open').forEach((open) => {
      if (open !== entry) {
        open.classList.remove('actions-open');
      }
    });
    if (entry) {
      entry.classList.toggle('actions-open');
    }
  });

  function appendBubble(group, body, message, statusText, localCreatedAt) {
    const entry = document.createElement('div');
    entry.className = 'chat-message-entry';
    const bubble = document.createElement('p');
    bubble.className = 'chat-bubble';
    bubble.textContent = body;
    if (message && message.id) {
      bubble.id = `chat-message-${message.id}`;
      bubble.dataset.messageId = String(message.id);
    }
    if (message && message.reply_to) {
      setReplyQuote(entry, message.reply_to);
    }
    entry.appendChild(bubble);

    let status = null;
    const meta = document.createElement('span');
    meta.className = 'chat-message-meta';
    const time = document.createElement('time');
    time.className = 'chat-message-time';
    const createdAt = (message && message.created_at) || localCreatedAt;
    if (createdAt) {
      time.dateTime = createdAt;
      time.textContent = formatTime(createdAt);
    }
    meta.appendChild(time);
    if (statusText) {
      status = document.createElement('small');
      status.className = 'chat-message-status';
      status.textContent = statusText;
      meta.appendChild(status);
    }
    if (Number(group.dataset.senderId) === currentUserId && message && message.id) {
      addTick(meta, message.id, message.read_at);
    }
    entry.appendChild(meta);
    if (message && message.id) {
      decorateMessageEntry(entry, message);
    }
    group.appendChild(entry);
    return { bubble, entry, status };
  }

  function updateLastMessageId(id) {
    lastMessageId = Math.max(lastMessageId, Number(id) || 0);
  }

  function applyChangedMessage(message) {
    const bubble = document.getElementById(`chat-message-${message.id}`);
    if (!bubble) {
      addServerMessage(message);
      return;
    }
    const entry = bubble.closest('.chat-message-entry');
    if (!entry) {
      return;
    }
    if (!entry.querySelector('.chat-edit-form')) {
      bubble.textContent = message.body;
    }
    decorateMessageEntry(entry, message);
    refreshMessageQuotes(message);
  }

  function refreshMessageQuotes(message, replacement) {
    const preview = replacement || (
      message.unsent ? 'Message unsent' : message.body.slice(0, 180)
    );
    document.querySelectorAll(`[data-quote-target="${message.id}"]`).forEach((quote) => {
      const body = quote.querySelector('span');
      if (body) {
        body.textContent = preview;
      } else if (quote.classList.contains('chat-pinned-quote')) {
        quote.textContent = preview;
      }
    });
  }

  function removeMessageEntry(entry) {
    const group = entry.closest('.chat-message-group');
    const day = group && group.dataset.day;
    refreshMessageQuotes(
      { id: entry.dataset.messageEntry },
      'Original message unavailable',
    );
    entry.remove();
    if (group && !group.querySelector('.chat-message-entry')) {
      group.remove();
      if (day && !chatMessages.querySelector(`.chat-message-group[data-day="${day}"]`)) {
        const divider = chatMessages.querySelector(`.chat-date-divider[data-day="${day}"]`);
        if (divider) {
          divider.remove();
        }
      }
    }
    if (!chatMessages.querySelector('.chat-message-entry')) {
      const empty = document.createElement('div');
      empty.className = 'chat-empty';
      empty.textContent = 'Start a conversation and ask questions that help verify the item.';
      chatMessages.appendChild(empty);
    }
  }

  function addServerMessage(message) {
    if (document.getElementById(`chat-message-${message.id}`)) {
      return false;
    }

    const pendingIndex = message.sender_id === currentUserId
      ? pendingMessages.findIndex(
        (pending) => !pending.messageId && pending.body === message.body,
      )
      : -1;

    if (pendingIndex !== -1) {
      const pending = pendingMessages.splice(pendingIndex, 1)[0];
      pending.bubble.id = `chat-message-${message.id}`;
      pending.bubble.dataset.messageId = String(message.id);
      if (pending.status) {
        pending.status.remove();
      }
      const time = pending.entry.querySelector('.chat-message-time');
      time.dateTime = message.created_at;
      time.textContent = formatTime(message.created_at);
      addTick(pending.entry.querySelector('.chat-message-meta'), message.id, message.read_at);
      decorateMessageEntry(pending.entry, message);
      if (textarea && textarea.value === pending.originalText) {
        textarea.value = '';
        clearReply();
      }
      updateLastMessageId(message.id);
      return false;
    }

    const wasAtBottom = isAtBottom();
    const empty = chatMessages.querySelector('.chat-empty');
    if (empty) {
      empty.remove();
    }

    const senderId = Number(message.sender_id);
    const day = localDay(message.created_at);
    let group = lastGroup();
    if (
      !group ||
      Number(group.dataset.senderId) !== senderId ||
      group.dataset.day !== day
    ) {
      group = makeGroup(senderId, day);
    }
    appendBubble(group, message.body, message, '');
    updateLastMessageId(message.id);

    if (wasAtBottom) {
      scrollToNewest();
    } else {
      unreadCount += 1;
      updateUnreadButton();
    }
    return true;
  }

  async function pollMessages() {
    if (
      pollInFlight ||
      sending ||
      pollingStopped ||
      document.hidden
    ) {
      return;
    }

    pollInFlight = true;
    try {
      const query = new URLSearchParams({
        after_id: String(lastMessageId),
        changed_after: changeCursor,
      });
      if (document.visibilityState === 'visible') {
        query.set('visible', '1');
      }
      const response = await fetch(`${messagesUrl}?${query}`, {
        headers: { Accept: 'application/json' },
        credentials: 'same-origin',
        cache: 'no-store',
        signal: AbortSignal.timeout(15000),
      });
      let result = null;
      try {
        result = await response.json();
      } catch {
        result = null;
      }

      if (!response.ok) {
        if (response.status === 403) {
          pollStatus.textContent = result && result.error
            ? result.error
            : 'Messaging is unavailable.';
          pollStatus.hidden = false;
          pollingStopped = true;
          return;
        }
        throw new Error('Unable to refresh messages.');
      }

      pollStatus.hidden = true;
      for (const message of result.messages) {
        addServerMessage(message);
      }
      for (const message of result.changed_messages || []) {
        applyChangedMessage(message);
      }
      renderPinnedMessages(result.pinned_messages || []);
      if (result.change_cursor) {
        changeCursor = result.change_cursor;
      }
      updateLastMessageId(result.last_message_id);
      for (const id of result.read_message_ids || []) {
        const tick = chatMessages.querySelector(`[data-message-ticks="${id}"]`);
        if (tick) {
          tick.classList.add('is-read');
          tick.textContent = '✓✓';
          tick.setAttribute('aria-label', 'Read');
        }
      }
    } catch {
      pollStatus.textContent = "Couldn't refresh messages. Retrying...";
      pollStatus.hidden = false;
    } finally {
      pollInFlight = false;
    }
  }

  if (form && textarea && sendButton && sendError) {
    async function sendMessage() {
      const originalText = textarea.value;
      const body = originalText.trim();
      const replyToId = replyToInput ? replyToInput.value : '';
      if (!body) {
        if (sending) {
          return;
        }
        sendError.textContent = 'Please enter a message before sending.';
        sendError.hidden = false;
        textarea.focus();
        return;
      }

      sendError.hidden = true;
      sending += 1;
      textarea.value = '';
      clearReply();
      textarea.focus();

      const wasAtBottom = isAtBottom();
      const empty = chatMessages.querySelector('.chat-empty');
      if (empty) {
        empty.remove();
      }
      const localCreatedAt = new Date().toISOString();
      const day = localDay(localCreatedAt);
      let group = lastGroup();
      if (
        !group ||
        Number(group.dataset.senderId) !== currentUserId ||
        group.dataset.day !== day
      ) {
        group = makeGroup(currentUserId, day);
      }
      const pending = {
        body,
        group,
        entry: null,
        messageId: null,
        originalText,
        ...appendBubble(group, body, null, 'Sending...', localCreatedAt),
      };

      if (wasAtBottom) {
        scrollToNewest();
      } else {
        unreadCount += 1;
        updateUnreadButton();
      }

      // Send one at a time, in order, without blocking the next message.
      const previous = sendQueue;
      let release;
      sendQueue = new Promise((resolve) => { release = resolve; });
      await previous;

      try {
        const csrfToken = form.querySelector('[name=csrfmiddlewaretoken]').value;
        const response = await fetch(form.action, {
          method: 'POST',
          signal: AbortSignal.timeout(15000),
          headers: {
            Accept: 'application/json',
            'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
            'X-CSRFToken': csrfToken,
          },
          credentials: 'same-origin',
          body: new URLSearchParams({ body, reply_to_id: replyToId }),
        });
        let result = null;
        try {
          result = await response.json();
        } catch {
          result = null;
        }

        if (!response.ok) {
          pending.serverMayHaveSaved = response.status >= 500;
          throw new Error(
            result && result.error
              ? result.error
              : 'Unable to send your message. Your text is still here.',
          );
        }

        pending.serverMayHaveSaved = true;
        const message = result.message;
        pending.bubble.id = `chat-message-${message.id}`;
        pending.bubble.dataset.messageId = String(message.id);
        pending.status.remove();
        const time = pending.entry.querySelector('.chat-message-time');
        time.dateTime = message.created_at;
        time.textContent = formatTime(message.created_at);
        addTick(pending.entry.querySelector('.chat-message-meta'), message.id, message.read_at);
        decorateMessageEntry(pending.entry, message);
        pending.messageId = message.id;
        updateLastMessageId(message.id);
      } catch (error) {
        if (error.name === 'TimeoutError') {
          pending.serverMayHaveSaved = true;
        }
        if (!textarea.value) {
          textarea.value = originalText;
        }
        pending.status.textContent = 'Failed to send';
        pending.status.classList.add('failed');
        if (pending.serverMayHaveSaved) {
          pendingMessages.push(pending);
        }
        sendError.textContent = error.message || 'Unable to send your message. Your text is still here.';
        sendError.hidden = false;
      } finally {
        sending -= 1;
        release();
      }
    }

    form.addEventListener('submit', (event) => {
      event.preventDefault();
      sendMessage();
    });

    textarea.addEventListener('keydown', (event) => {
      if (
        event.key === 'Enter' &&
        !event.shiftKey &&
        !event.isComposing &&
        event.keyCode !== 229
      ) {
        event.preventDefault();
        sendMessage();
      }
    });

    newlineButton.addEventListener('click', () => {
      const start = textarea.selectionStart;
      const end = textarea.selectionEnd;
      textarea.setRangeText('\n', start, end, 'end');
      textarea.focus();
    });
  }

  let actionInFlight = false;

  async function postMessageAction(messageId, action, fields, applyChanges) {
    if (actionInFlight) {
      return null;
    }
    if (!form || !sendError) {
      pollStatus.textContent = 'Message actions are unavailable while this chat is blocked.';
      pollStatus.hidden = false;
      return null;
    }
    actionInFlight = true;
    try {
      const csrfToken = form.querySelector('[name=csrfmiddlewaretoken]').value;
      const response = await fetch(`${actionsUrlPrefix}${messageId}/actions/`, {
        method: 'POST',
        headers: {
          Accept: 'application/json',
          'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
          'X-CSRFToken': csrfToken,
        },
        credentials: 'same-origin',
        body: new URLSearchParams({ action, ...(fields || {}) }),
      });
      let result = null;
      try {
        result = await response.json();
      } catch {
        result = null;
      }
      if (!response.ok) {
        throw new Error(result && result.error ? result.error : 'Unable to update this message.');
      }
      sendError.hidden = true;
      if (result.deleted) {
        const entry = document.querySelector(`[data-message-entry="${messageId}"]`);
        if (entry) {
          removeMessageEntry(entry);
        }
      } else if (result.message && applyChanges !== false) {
        applyChangedMessage(result.message);
      }
      if (result.pinned_messages) {
        renderPinnedMessages(result.pinned_messages);
      }
      return result;
    } catch (error) {
      sendError.textContent = error.message || 'Unable to update this message.';
      sendError.hidden = false;
      return null;
    } finally {
      actionInFlight = false;
    }
  }

  function beginEdit(entry) {
    if (entry.querySelector('.chat-edit-form')) {
      return;
    }
    const bubble = entry.querySelector('.chat-bubble');
    const editor = document.createElement('div');
    editor.className = 'chat-edit-form';
    const input = document.createElement('textarea');
    input.maxLength = 4000;
    input.value = bubble.innerText || bubble.textContent;
    const buttons = document.createElement('div');
    buttons.className = 'chat-edit-form-actions';
    const cancel = document.createElement('button');
    cancel.type = 'button';
    cancel.textContent = 'Cancel';
    const save = document.createElement('button');
    save.type = 'button';
    save.textContent = 'Save';
    buttons.append(cancel, save);
    editor.append(input, buttons);
    bubble.hidden = true;
    entry.insertBefore(editor, bubble);
    input.focus();

    cancel.addEventListener('click', () => {
      editor.remove();
      bubble.hidden = false;
    });
    save.addEventListener('click', async () => {
      const result = await postMessageAction(
        entry.dataset.messageEntry,
        'edit',
        { body: input.value },
        false,
      );
      if (result) {
        editor.remove();
        bubble.hidden = false;
        applyChangedMessage(result.message);
      }
    });
  }

  document.addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) {
      return;
    }
    const actionButton = target.closest('[data-message-action]');
    if (actionButton) {
      event.preventDefault();
      const messageId = actionButton.dataset.messageId;
      const action = actionButton.dataset.messageAction;
      const entry = document.querySelector(`[data-message-entry="${messageId}"]`);
      const menu = actionButton.closest('details');
      if (menu) {
        menu.open = false;
      }
      if (action === 'reply') {
        if (entry) {
          setReplyTo(entry);
        }
      } else if (action === 'edit') {
        if (entry) {
          beginEdit(entry);
        }
      } else {
        postMessageAction(messageId, action);
      }
      return;
    }

    const quote = target.closest('[data-quote-target]');
    if (quote && quote.dataset.quoteTarget) {
      event.preventDefault();
      scrollToQuote(quote.dataset.quoteTarget);
    }
  });

  if (replyPreview && replyPreviewQuote) {
    document.getElementById('chat-reply-cancel').addEventListener('click', clearReply);
  }

  let swipeStart = null;
  chatMessages.addEventListener('pointerdown', (event) => {
    const target = event.target instanceof Element ? event.target : null;
    const entry = target && target.closest('.chat-message-entry');
    if (!entry || target.closest('button, details')) {
      return;
    }
    swipeStart = {
      entry,
      pointerId: event.pointerId,
      x: event.clientX,
      y: event.clientY,
    };
  });
  document.addEventListener('pointerup', (event) => {
    if (!swipeStart || event.pointerId !== swipeStart.pointerId) {
      return;
    }
    const deltaX = event.clientX - swipeStart.x;
    const deltaY = event.clientY - swipeStart.y;
    if (deltaX > 55 && deltaX > Math.abs(deltaY) * 1.25) {
      setReplyTo(swipeStart.entry);
    }
    swipeStart = null;
  });
  document.addEventListener('pointercancel', () => {
    swipeStart = null;
  });

  scrollLatestButton.addEventListener('click', scrollToNewest);
  chatMessages.addEventListener('scroll', () => {
    if (unreadCount > 0 && isAtBottom()) {
      unreadCount = 0;
      updateUnreadButton();
    }
  });

  scrollToNewest();
  // Some browsers restore an old position or finish layout late, so repeat it.
  if ('scrollRestoration' in window.history) {
    window.history.scrollRestoration = 'manual';
  }
  window.addEventListener('load', () => window.requestAnimationFrame(scrollToNewest));
  window.addEventListener('pageshow', () => window.requestAnimationFrame(scrollToNewest));
  pollMessages();
  window.setInterval(pollMessages, 3000);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) {
      pollMessages();
    }
  });
})();
