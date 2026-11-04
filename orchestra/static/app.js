// OrchestraAI — Frontend Controller App

function escapeHTML(str) {
    if (str === null || str === undefined) return "";
    return String(str)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}
const escapeHtml = escapeHTML;

document.addEventListener("DOMContentLoaded", () => {
    // UI Elements
    const chatForm = document.getElementById("chat-form");
    const userInput = document.getElementById("user-input");
    const chatMessages = document.getElementById("chat-messages");
    const welcomeScreen = document.getElementById("welcome-screen");
    const chatLoading = document.getElementById("chat-loading");
    const loadingStatus = document.getElementById("loading-status");
    
    const sidebar = document.getElementById("app-sidebar");
    const sidebarToggle = document.getElementById("sidebar-toggle");
    const btnCloseSidebar = document.getElementById("btn-close-sidebar");
    const btnNewChat = document.getElementById("btn-new-chat");
    
    const providerStatusList = document.getElementById("provider-status-list");
    const routingTableBody = document.getElementById("routing-table-body");
    
    const btnClear = document.getElementById("btn-clear");
    const btnClearMobile = document.getElementById("clear-chat-mobile");
    const btnExport = document.getElementById("btn-export");
    
    const quickPromptCards = document.querySelectorAll(".quick-prompt-card");

    const userGreetingName = document.getElementById("user-greeting-name");
    const userAvatarBtn = document.getElementById("user-avatar-btn");
    const sidebarToggleDesktop = document.getElementById("sidebar-toggle-desktop");
    const appContainer = document.querySelector(".app-container");

    // API Key Elements
    const inputNvidiaKey = document.getElementById("input-nvidia-key");
    const inputGroqKey = document.getElementById("input-groq-key");
    const inputGeminiKey = document.getElementById("input-gemini-key");
    const btnSaveApiKeys = document.getElementById("btn-save-api-keys");
    const apiKeysFeedback = document.getElementById("api-keys-feedback");
    const toggleKeyBtns = document.querySelectorAll(".btn-toggle-key");

    // Local State
    let activeOverrideProvider = ""; // "gemini", "groq", "cerebras", or ""
    let chatHistory = [];

    // Initialize Page
    loadApiKeys();
    fetchSystemStatus();
    fetchRoutingTable();
    fetchUserProfile();
    loadChatHistory();

    // --- Sidebar Toggle Logic (Works on both Desktop & Mobile) ---
    function toggleSidebar(e) {
        if (e) e.stopPropagation();
        if (window.innerWidth <= 768) {
            if (sidebar) sidebar.classList.toggle("active");
        } else {
            if (appContainer) appContainer.classList.toggle("sidebar-collapsed");
        }
    }

    if (sidebarToggleDesktop) {
        sidebarToggleDesktop.addEventListener("click", toggleSidebar);
    }
    if (sidebarToggle) {
        sidebarToggle.addEventListener("click", toggleSidebar);
    }
    if (btnCloseSidebar) {
        btnCloseSidebar.addEventListener("click", toggleSidebar);
    }

    // Close Sidebar clicking outside on mobile
    document.addEventListener("click", (e) => {
        if (window.innerWidth <= 768 && sidebar && sidebar.classList.contains("active")) {
            if (!sidebar.contains(e.target) && e.target !== sidebarToggle && e.target !== btnCloseSidebar) {
                sidebar.classList.remove("active");
            }
        }
    });

    // --- Custom API Keys Management & Priority Ordering ---
    const customKeysListContainer = document.getElementById("custom-keys-list");
    const btnAddCustomKey = document.getElementById("btn-add-custom-key");
    const btnAddKeyHeader = document.getElementById("btn-add-key-header");
    const btnAddKeyInline = document.getElementById("btn-add-key-inline");

    let customKeysState = [];

    // Auto-detect provider based on key format
    function detectProvider(key) {
        if (!key) return { provider: "unknown", display_name: "Paste key to detect...", icon: "🔑" };
        const k = key.trim();
        if (k.startsWith("gsk_")) {
            return { provider: "groq", display_name: "Groq", icon: "⚡" };
        }
        if (k.startsWith("nvapi-")) {
            return { provider: "nvidia_nim", display_name: "NVIDIA NIM", icon: "🟢" };
        }
        if (k.startsWith("AIzaSy") || k.startsWith("AIza") || k.startsWith("AQ.") || k.startsWith("ya29.")) {
            return { provider: "gemini", display_name: "Google Gemini", icon: "✨" };
        }
        if (k.startsWith("sk-ant-")) {
            return { provider: "claude", display_name: "Claude (Anthropic)", icon: "🟣" };
        }
        if (k.startsWith("sk-or-")) {
            return { provider: "openrouter", display_name: "OpenRouter", icon: "🌐" };
        }
        if (k.startsWith("sk-proj-") || (k.startsWith("sk-") && k.length >= 20)) {
            return { provider: "openai", display_name: "OpenAI / Compatible", icon: "🧠" };
        }
        if (k.startsWith("http://") || k.startsWith("https://") || k.includes(":11434")) {
            return { provider: "ollama", display_name: "Ollama (Local)", icon: "🦙" };
        }
        return { provider: "custom", display_name: "Custom Key", icon: "🔑" };
    }

    function syncInputsToState() {
        if (!customKeysListContainer) return;
        const inputs = customKeysListContainer.querySelectorAll(".custom-key-input");
        inputs.forEach(input => {
            const idx = parseInt(input.dataset.index);
            if (!isNaN(idx) && customKeysState[idx]) {
                const val = input.value.trim();
                customKeysState[idx].key = val;
                if (val && !val.includes("••••")) {
                    const det = detectProvider(val);
                    customKeysState[idx].provider = det.provider;
                    customKeysState[idx].display_name = det.display_name;
                    customKeysState[idx].icon = det.icon;
                }
            }
        });
    }

    function renderCustomKeys() {
        if (!customKeysListContainer) return;
        customKeysListContainer.innerHTML = "";

        if (customKeysState.length === 0) {
            addNewKeySlot();
            return;
        }

        customKeysState.forEach((item, index) => {
            const card = document.createElement("div");
            card.className = `custom-key-card ${index === 0 ? 'primary-key' : ''}`;
            card.dataset.index = index;

            const det = detectProvider(item.key || "");
            const displayName = item.display_name || det.display_name;
            const icon = item.icon || det.icon;

            // Generate dropdown options for priority drawer
            let priorityOptions = "";
            for (let p = 1; p <= customKeysState.length; p++) {
                const isSelected = (p === index + 1) ? "selected" : "";
                const primaryBadge = (p === 1) ? " (Primary)" : "";
                priorityOptions += `<option value="${p}" ${isSelected}>P${p}${primaryBadge}</option>`;
            }

            card.innerHTML = `
                <div class="key-card-header">
                    <div class="key-priority-select-wrap" title="Change priority ranking">
                        <select class="key-priority-select" data-index="${index}" aria-label="Select priority">
                            ${priorityOptions}
                        </select>
                    </div>
                    <span class="key-detected-tag" id="det-tag-${index}">${icon} ${escapeHTML(displayName)}</span>
                    <div class="key-actions-row">
                        <button type="button" class="btn-key-action btn-move-up" data-index="${index}" title="Move Up (Higher Priority)" ${index === 0 ? 'disabled style="opacity:0.3;cursor:not-allowed;"' : ''}>▲</button>
                        <button type="button" class="btn-key-action btn-move-down" data-index="${index}" title="Move Down (Lower Priority)" ${index === customKeysState.length - 1 ? 'disabled style="opacity:0.3;cursor:not-allowed;"' : ''}>▼</button>
                        <button type="button" class="btn-key-action btn-delete-key" data-index="${index}" title="Delete Key">✕</button>
                    </div>
                </div>
                <div class="api-key-input-wrapper">
                    <input type="password" class="api-key-field custom-key-input" data-index="${index}" placeholder="Paste API key (Groq, NIM, Gemini, Claude...)" value="${escapeHTML(item.key || '')}" autocomplete="off" />
                    <button type="button" class="btn-toggle-key" title="Show/Hide Key">👁️</button>
                </div>
            `;

            // Priority drawer dropdown change listener
            const prioritySelect = card.querySelector(".key-priority-select");
            prioritySelect.addEventListener("change", (e) => {
                const targetIdx = parseInt(e.target.value) - 1;
                if (!isNaN(targetIdx) && targetIdx !== index && targetIdx >= 0 && targetIdx < customKeysState.length) {
                    syncInputsToState();
                    const [moved] = customKeysState.splice(index, 1);
                    customKeysState.splice(targetIdx, 0, moved);
                    updatePriorities();
                    renderCustomKeys();
                }
            });

            // Toggle visibility listener
            const toggleBtn = card.querySelector(".btn-toggle-key");
            const inputField = card.querySelector(".custom-key-input");
            toggleBtn.addEventListener("click", () => {
                if (inputField.type === "password") {
                    inputField.type = "text";
                    toggleBtn.textContent = "🔒";
                } else {
                    inputField.type = "password";
                    toggleBtn.textContent = "👁️";
                }
            });

            // Live auto-detection on keystroke / paste
            inputField.addEventListener("input", (e) => {
                const val = e.target.value.trim();
                customKeysState[index].key = val;
                const d = detectProvider(val);
                customKeysState[index].provider = d.provider;
                customKeysState[index].display_name = d.display_name;
                customKeysState[index].icon = d.icon;
                const tag = card.querySelector(`#det-tag-${index}`);
                if (tag) tag.innerHTML = `${d.icon} ${escapeHTML(d.display_name)}`;
            });

            // Up/Down/Delete button handlers
            card.querySelector(".btn-move-up").addEventListener("click", () => {
                if (index > 0) {
                    syncInputsToState();
                    const temp = customKeysState[index];
                    customKeysState[index] = customKeysState[index - 1];
                    customKeysState[index - 1] = temp;
                    updatePriorities();
                    renderCustomKeys();
                }
            });

            card.querySelector(".btn-move-down").addEventListener("click", () => {
                if (index < customKeysState.length - 1) {
                    syncInputsToState();
                    const temp = customKeysState[index];
                    customKeysState[index] = customKeysState[index + 1];
                    customKeysState[index + 1] = temp;
                    updatePriorities();
                    renderCustomKeys();
                }
            });

            card.querySelector(".btn-delete-key").addEventListener("click", () => {
                syncInputsToState();
                customKeysState.splice(index, 1);
                updatePriorities();
                renderCustomKeys();
            });

            customKeysListContainer.appendChild(card);
        });
    }

    function updatePriorities() {
        customKeysState.forEach((item, idx) => {
            item.priority = idx + 1;
        });
    }

    function addNewKeySlot(targetPriority = null) {
        syncInputsToState();
        const newEntry = {
            id: "key_" + Date.now(),
            key: "",
            provider: "custom",
            priority: customKeysState.length + 1,
            display_name: "Paste key to detect...",
            icon: "🔑",
            is_active: true
        };
        if (targetPriority !== null && targetPriority >= 1 && targetPriority <= customKeysState.length + 1) {
            customKeysState.splice(targetPriority - 1, 0, newEntry);
        } else {
            customKeysState.push(newEntry);
        }
        updatePriorities();
        renderCustomKeys();
        setTimeout(() => {
            if (customKeysListContainer) {
                const inputs = customKeysListContainer.querySelectorAll(".custom-key-input");
                if (inputs.length > 0) {
                    const idx = (targetPriority !== null && targetPriority >= 1) ? targetPriority - 1 : inputs.length - 1;
                    const targetInput = inputs[idx] || inputs[inputs.length - 1];
                    if (targetInput) {
                        targetInput.focus();
                        targetInput.scrollIntoView({ behavior: "smooth", block: "nearest" });
                    }
                }
            }
        }, 60);
    }

    if (btnAddCustomKey) {
        btnAddCustomKey.addEventListener("click", (e) => {
            e.preventDefault();
            addNewKeySlot();
        });
    }
    if (btnAddKeyHeader) {
        btnAddKeyHeader.addEventListener("click", (e) => {
            e.preventDefault();
            e.stopPropagation();
            const details = btnAddKeyHeader.closest("details");
            if (details) details.open = true;
            addNewKeySlot();
        });
    }
    if (btnAddKeyInline) {
        btnAddKeyInline.addEventListener("click", (e) => {
            e.preventDefault();
            e.stopPropagation();
            addNewKeySlot();
        });
    }

    async function loadApiKeys() {
        try {
            const res = await fetch("/api/keys");
            if (res.ok) {
                const data = await res.json();
                if (data.custom_keys && Array.isArray(data.custom_keys) && data.custom_keys.length > 0) {
                    customKeysState = data.custom_keys;
                } else {
                    customKeysState = [];
                    if (data.groq_configured) {
                        customKeysState.push({ id: "key_1", key: data.groq_masked || "", provider: "groq", priority: 1, display_name: "Groq", icon: "⚡" });
                    }
                    if (data.nvidia_nim_configured) {
                        customKeysState.push({ id: "key_2", key: data.nvidia_nim_masked || "", provider: "nvidia_nim", priority: 2, display_name: "NVIDIA NIM", icon: "🟢" });
                    }
                    if (data.gemini_configured) {
                        customKeysState.push({ id: "key_3", key: data.gemini_masked || "", provider: "gemini", priority: 3, display_name: "Google Gemini", icon: "✨" });
                    }
                    if (customKeysState.length === 0) {
                        customKeysState.push({ id: "key_1", key: "", provider: "custom", priority: 1, display_name: "Paste key to detect...", icon: "🔑" });
                    }
                }
                renderCustomKeys();
            }
        } catch (err) {
            console.error("Failed to load API keys:", err);
            addNewKeySlot();
        }
    }

    if (btnSaveApiKeys) {
        btnSaveApiKeys.addEventListener("click", async () => {
            syncInputsToState();

            const keysToSend = customKeysState.filter(k => k.key && k.key.length > 0);
            if (keysToSend.length === 0) {
                showApiKeyFeedback("Please enter at least one API key to save.", "error");
                return;
            }

            btnSaveApiKeys.disabled = true;
            btnSaveApiKeys.textContent = "⏳ Saving...";

            try {
                const res = await fetch("/api/keys", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        custom_keys: keysToSend
                    })
                });

                const data = await res.json();
                if (res.ok) {
                    showApiKeyFeedback("✅ Keys saved with priority order!", "success");
                    if (data.custom_keys && Array.isArray(data.custom_keys)) {
                        customKeysState = data.custom_keys;
                        renderCustomKeys();
                    }
                    fetchSystemStatus();
                    fetchRoutingTable();
                } else {
                    showApiKeyFeedback("❌ " + (data.detail || "Failed to save keys."), "error");
                }
            } catch (err) {
                showApiKeyFeedback("❌ Network error saving keys.", "error");
            } finally {
                btnSaveApiKeys.disabled = false;
                btnSaveApiKeys.textContent = "💾 Save & Apply Priority";
            }
        });
    }

    function showApiKeyFeedback(msg, type) {
        if (!apiKeysFeedback) return;
        apiKeysFeedback.textContent = msg;
        apiKeysFeedback.className = `api-keys-feedback ${type}`;
        apiKeysFeedback.classList.remove("hidden");
        setTimeout(() => {
            apiKeysFeedback.classList.add("hidden");
        }, 5000);
    }

    function showApiAlertBanner(msg) {
        if (!chatMessages || !msg) return;
        const banner = document.createElement("div");
        banner.className = "chat-api-alert-banner";
        banner.innerHTML = `<span>⚠️</span><div><strong>API Notice:</strong> ${escapeHtml(msg)}</div>`;
        chatMessages.appendChild(banner);
        chatMessages.scrollTop = chatMessages.scrollHeight;
    }

    // Compose / New Chat button handler
    if (btnNewChat) {
        btnNewChat.addEventListener("click", () => {
            if (userInput) {
                userInput.value = "";
                userInput.focus();
            }
            if (chatMessages) chatMessages.innerHTML = "";
            if (welcomeScreen) welcomeScreen.classList.remove("hidden");
        });
    }

    // Quick Prompt Cards click handler
    quickPromptCards.forEach(card => {
        card.addEventListener("click", () => {
            const prompt = card.getAttribute("data-prompt");
            if (userInput) {
                userInput.value = prompt;
                userInput.focus();
            }
        });
    });

    // Chat form submit handler
    chatForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const text = userInput.value.trim();
        if (!text) return;

        // Clear input field
        userInput.value = "";

        // Add user bubble
        appendMessageBubble("user", text);
        
        // Hide welcome screen
        welcomeScreen.classList.add("hidden");

        // Close sidebar if open on mobile
        if (window.innerWidth <= 768) {
            sidebar.classList.remove("active");
        }

        // Show loading spinner
        showLoader("Classifying task routing...");

        // Update history sidebar
        renderSidebarHistory();

        try {
            const response = await fetch("/api/chat", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    prompt: text,
                    provider_override: activeOverrideProvider
                })
            });

            if (!response.ok) {
                const errData = await response.json();
                throw new Error(errData.detail || "Server error occurred");
            }

            const data = await response.json();
            
            // Hide loader
            hideLoader();

            // Check for API key warning notice
            if (data.api_alert) {
                showApiAlertBanner(data.api_alert);
            }

            // Add assistant bubble
            appendMessageBubble("assistant", data.content, data);
            
            // Update history sidebar again
            renderSidebarHistory();

            // Refresh user name in case they just introduced themselves (e.g. "my name is Alex")
            if (text.toLowerCase().includes("my name is")) {
                fetchUserProfile();
            }

        } catch (error) {
            hideLoader();
            appendMessageBubble("assistant", `❌ **Error:** ${error.message}. Please verify your API keys are configured and try again.`);
        }
    });

    // Clear Memory handler
    const clearMemoryAction = async () => {
        if (confirm("Are you sure you want to clear the conversation memory?")) {
            try {
                const response = await fetch("/api/clear", { method: "POST" });
                if (response.ok) {
                    chatMessages.innerHTML = "";
                    welcomeScreen.classList.remove("hidden");
                    chatHistory = [];
                }
            } catch (error) {
                console.error("Failed to clear chat memory:", error);
            }
        }
    };
    if (btnClear) btnClear.addEventListener("click", clearMemoryAction);
    if (btnClearMobile) btnClearMobile.addEventListener("click", clearMemoryAction);

    // Export Chat History handler
    if (btnExport) {
        btnExport.addEventListener("click", () => {
            if (chatHistory.length === 0) {
                alert("No conversation history to export.");
                return;
            }
            const dataStr = "data:text/json;charset=utf-8," + encodeURIComponent(JSON.stringify(chatHistory, null, 2));
            const downloadAnchor = document.createElement('a');
            downloadAnchor.setAttribute("href", dataStr);
            downloadAnchor.setAttribute("download", `orchestra_chat_${new Date().toISOString().slice(0,10)}.json`);
            document.body.appendChild(downloadAnchor);
            downloadAnchor.click();
            downloadAnchor.remove();
        });
    }

    // --- API Functions ---

    // Fetch API status & configurations
    async function fetchSystemStatus() {
        if (!providerStatusList) return;
        try {
            const response = await fetch("/api/status");
            if (!response.ok) throw new Error();
            const data = await response.json();
            
            // Render providers list in sidebar
            providerStatusList.innerHTML = "";
            data.providers.forEach(p => {
                const statusDotClass = p.configured ? "active" : "inactive";
                const statusTagText = p.configured ? "Active" : "Disabled";
                const statusTagClass = p.configured ? "active" : "inactive";
                
                const row = document.createElement("div");
                row.className = "provider-status-row";
                row.innerHTML = `
                    <div class="provider-info">
                        <span class="provider-status-dot ${statusDotClass}"></span>
                        <span>${p.display_name}</span>
                    </div>
                    <span class="status-tag ${statusTagClass}">${statusTagText}</span>
                `;
                providerStatusList.appendChild(row);
            });
        } catch (error) {
            if (providerStatusList) {
                providerStatusList.innerHTML = `<div class="provider-loading" style="color:red">Failed to reach API server</div>`;
            }
        }
    }

    // Fetch routing matrix for sidebar display
    async function fetchRoutingTable() {
        if (!routingTableBody) return;
        try {
            const response = await fetch("/api/models");
            if (!response.ok) throw new Error();
            const data = await response.json();
            
            routingTableBody.innerHTML = "";
            data.routes.forEach(r => {
                const row = document.createElement("tr");
                row.innerHTML = `
                    <td>
                        <strong>${r.task_type}</strong>
                        <span class="sub">${r.description}</span>
                    </td>
                    <td>${r.primary_model} <span class="sub">${r.primary_provider.toUpperCase()}</span></td>
                `;
                routingTableBody.appendChild(row);
            });
        } catch (error) {
            console.error("Failed to load routing table:", error);
        }
    }

    // Load existing history from backend
    async function loadChatHistory() {
        try {
            const response = await fetch("/api/history");
            if (!response.ok) throw new Error();
            const data = await response.json();
            
            chatHistory = data.history || [];
            chatMessages.innerHTML = ""; // Clear existing messages
            
            if (chatHistory.length > 0) {
                welcomeScreen.classList.add("hidden");
                chatHistory.forEach(entry => {
                    // Reconstruct meta-structure for assistant bubbles
                    const meta = entry.role === "assistant" ? {
                        task_type: entry.task_type,
                        model_used: entry.model_used,
                        provider_used: entry.provider,
                        latency_ms: 0,
                        used_fallback: false
                    } : null;
                    appendMessageBubble(entry.role, entry.content, meta, false);
                });
            } else {
                welcomeScreen.classList.remove("hidden");
            }
            renderSidebarHistory();
        } catch (error) {
            console.error("Failed to fetch history:", error);
        }
    }

    // Fetch User Profile facts and greeting
    async function fetchUserProfile() {
        try {
            const response = await fetch("/api/profile");
            if (response.ok) {
                const data = await response.json();
                if (data.name) {
                    if (userGreetingName) userGreetingName.innerText = data.name;
                    if (userAvatarBtn) userAvatarBtn.innerText = data.name.charAt(0).toUpperCase();
                }
            }
        } catch (err) {
            console.error("Failed to load user profile:", err);
        }
    }

    // Helper to calculate date category ("today" or "before")
    function getCategory(timestamp) {
        const entryDate = new Date(timestamp);
        const now = new Date();
        
        // Set both to midnight to compare days accurately
        const todayMidnight = new Date(now.getFullYear(), now.getMonth(), now.getDate());
        const entryMidnight = new Date(entryDate.getFullYear(), entryDate.getMonth(), entryDate.getDate());
        
        const diffTime = todayMidnight - entryMidnight;
        const diffDays = Math.floor(diffTime / (1000 * 60 * 60 * 24));
        
        if (diffDays <= 0) {
            return "today";
        } else {
            return "before";
        }
    }

    // Render unique user messages in Today and Before sections
    function renderSidebarHistory() {
        const sections = {
            today: {
                list: document.getElementById("history-list-today"),
                container: document.getElementById("section-today"),
                count: 0
            },
            before: {
                list: document.getElementById("history-list-before"),
                container: document.getElementById("section-before"),
                count: 0
            }
        };

        // Check if elements exist
        if (!sections.today.list || !sections.before.list) return;

        // Clear all lists
        Object.keys(sections).forEach(key => {
            if (sections[key].list) {
                sections[key].list.innerHTML = "";
            }
        });

        // Filter for user messages
        const userMsgs = chatHistory.filter(entry => entry.role === "user");

        // Sort descending by timestamp (newest first)
        const sortedUserMsgs = [...userMsgs].sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp));

        if (sortedUserMsgs.length === 0) {
            // Show only Today section with a default mockup item, hide others
            Object.keys(sections).forEach(key => {
                if (sections[key].container) {
                    if (key === "today") {
                        sections[key].container.classList.remove("hidden");
                        sections[key].list.innerHTML = `
                            <div class="history-item active">
                                <span>Tell us about your capabilities</span>
                                <button class="item-menu-btn" aria-label="Chat actions">•••</button>
                            </div>
                        `;
                    } else {
                        sections[key].container.classList.add("hidden");
                    }
                }
            });
            return;
        }

        // Render sorted user messages into their respective sections
        sortedUserMsgs.forEach((entry, index) => {
            const category = getCategory(entry.timestamp);
            const sec = sections[category];
            if (!sec) return;

            sec.count++;

            const item = document.createElement("div");
            // Set active class on the very first (newest) history item
            const isActive = index === 0;
            const isKept = !!entry.keep;
            item.className = `history-item ${isActive ? 'active' : ''} ${isKept ? 'kept' : ''}`;
            item.setAttribute("data-timestamp", entry.timestamp);

            const pinHTML = isKept ? `<span class="history-item-pin-icon">📌</span>` : "";

            item.innerHTML = `
                <span>${escapeHTML(entry.content)}</span>
                ${pinHTML}
                <button class="item-menu-btn" aria-label="Chat actions">•••</button>
            `;

            // Click on item text or spacing (excluding 3 dots) to copy to input
            item.addEventListener("click", (e) => {
                // If clicked on the menu button, do nothing here
                if (e.target.classList.contains("item-menu-btn") || e.target.closest(".item-menu-btn")) {
                    return;
                }
                userInput.value = entry.content;
                userInput.focus();
            });

            // Menu button click handler
            const menuBtn = item.querySelector(".item-menu-btn");
            menuBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                showHistoryContextMenu(e, entry);
            });

            sec.list.appendChild(item);
        });

        // Hide/show section containers based on entry counts
        Object.keys(sections).forEach(key => {
            const sec = sections[key];
            if (sec.container) {
                if (sec.count > 0) {
                    sec.container.classList.remove("hidden");
                } else {
                    sec.container.classList.add("hidden");
                }
            }
        });
    }

    function escapeHTML(str) {
        return str.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    }

    // Context Menu for delete and toggle keep
    function showHistoryContextMenu(e, entry) {
        // Remove existing dropdown menus
        const existingMenus = document.querySelectorAll(".history-dropdown-menu");
        existingMenus.forEach(m => m.remove());

        // Create new dropdown menu
        const dropdown = document.createElement("div");
        dropdown.className = "history-dropdown-menu";

        const keepText = entry.keep ? "📌 Unkeep Chat" : "📌 Keep Chat";

        dropdown.innerHTML = `
            <button class="history-dropdown-item keep" type="button">
                ${keepText}
            </button>
            <button class="history-dropdown-item delete" type="button">
                🗑️ Delete
            </button>
        `;

        // Position the dropdown near the clicked button
        document.body.appendChild(dropdown);
        const rect = e.currentTarget.getBoundingClientRect();
        dropdown.style.top = `${rect.bottom + window.scrollY}px`;
        // Align dropdown right edge with button right edge
        dropdown.style.left = `${rect.right - dropdown.offsetWidth + window.scrollX}px`;

        // Prevent body clicks from closing this instantly during the current click event
        e.stopPropagation();

        // Event listener for Keep / Unkeep
        dropdown.querySelector(".keep").addEventListener("click", async (ev) => {
            ev.stopPropagation();
            dropdown.remove();
            await toggleKeepState(entry.timestamp);
        });

        // Event listener for Delete
        dropdown.querySelector(".delete").addEventListener("click", async (ev) => {
            ev.stopPropagation();
            dropdown.remove();
            if (confirm("Are you sure you want to delete this chat turn immediately?")) {
                await deleteChatTurn(entry.timestamp);
            }
        });
    }

    // Close any context menu when clicking outside
    document.addEventListener("click", (e) => {
        const openMenus = document.querySelectorAll(".history-dropdown-menu");
        openMenus.forEach(menu => {
            if (!menu.contains(e.target)) {
                menu.remove();
            }
        });
    });

    async function toggleKeepState(timestamp) {
        // Optimistic UI update
        const entry = chatHistory.find(m => m.timestamp === timestamp);
        let originalKeep = false;
        if (entry) {
            originalKeep = entry.keep;
            entry.keep = !entry.keep;
            renderSidebarHistory();
        }

        try {
            const response = await fetch("/api/history/toggle_keep", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ timestamp })
            });

            if (!response.ok) {
                throw new Error("Failed to toggle keep state on server");
            }

            const data = await response.json();
            // Sync with actual response
            if (entry) {
                entry.keep = data.keep;
                renderSidebarHistory();
            }
        } catch (error) {
            console.error("Error toggling keep state:", error);
            // Revert optimistic update
            if (entry) {
                entry.keep = originalKeep;
                renderSidebarHistory();
            }
            alert("Error: Could not save the pin state. Please try again.");
        }
    }

    async function deleteChatTurn(timestamp) {
        try {
            const response = await fetch("/api/history/delete", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ timestamp })
            });

            if (!response.ok) {
                throw new Error("Failed to delete chat turn on server");
            }

            // Reload all chat history (clears viewport & re-fetches from backend)
            await loadChatHistory();
        } catch (error) {
            console.error("Error deleting chat turn:", error);
            alert("Error: Could not delete the chat turn. Please try again.");
        }
    }

    // --- UI Render Helpers ---

    function showLoader(statusText) {
        loadingStatus.innerText = statusText;
        chatLoading.classList.remove("hidden");
        scrollToBottom();
    }

    function hideLoader() {
        chatLoading.classList.add("hidden");
    }

    function scrollToBottom() {
        chatMessages.scrollTop = chatMessages.scrollHeight;
    }

    // Render message bubble in flow
    function appendMessageBubble(role, text, metadata = null, updateLocalState = true) {
        const wrapper = document.createElement("div");
        wrapper.className = `chat-bubble-wrapper ${role}`;
        
        let metadataHTML = "";
        let toolsHTML = "";
        
        let isTerminalCommand = false;
        let isSandboxCode = false;
        let commandStr = "";
        let commandReasoning = "";
        
        if (role === "assistant" && text.startsWith("PENDING_TERMINAL_COMMAND:")) {
            isTerminalCommand = true;
            const parts = text.split(":");
            try {
                commandStr = atob(parts[1]); // decode base64
            } catch (err) {
                commandStr = parts[1];
            }
            commandReasoning = parts.slice(2).join(":");
        } else if (role === "assistant" && text.startsWith("PENDING_SANDBOX_CODE:")) {
            isSandboxCode = true;
            const parts = text.split(":");
            try {
                commandStr = atob(parts[1]); // decode base64
            } catch (err) {
                commandStr = parts[1];
            }
            commandReasoning = parts.slice(2).join(":");
        }
        
        // Add metadata headers for assistant
        if (role === "assistant" && metadata) {
            const providerClass = metadata.provider_used ? metadata.provider_used.toLowerCase() : "default";
            const fallbackHTML = metadata.used_fallback ? `<span class="msg-meta-pill fallback-tag">⚠ Fallback Used</span>` : "";
            const latencyText = metadata.latency_ms > 0 ? `<span class="msg-meta-pill latency">⏱ ${metadata.latency_ms.toFixed(0)}ms</span>` : "";
            
            const providerEmojiMap = {
                "nvidia_nim": "⚡",
                "nvidia": "⚡",
                "groq": "🟢",
                "gemini": "🔵",
                "ollama": "🦙",
                "pollinations": "🎨"
            };
            const providerEmoji = providerEmojiMap[providerClass] || "🟣";
            
            metadataHTML = `
                <div class="msg-metadata">
                    <span class="msg-meta-pill ${providerClass}">
                        ${providerEmoji} ${metadata.model_used}
                    </span>
                    <span class="msg-meta-pill task-type ${metadata.task_type === 'system_command' ? 'system-command' : ''}">
                        ${metadata.task_type === 'system_command' ? '💻 system_command' : metadata.task_type}
                    </span>
                    ${latencyText}
                    ${fallbackHTML}
                    <button class="msg-meta-pill tts-btn" onclick="toggleReadAloud(this)" title="Read Aloud" style="cursor:pointer; border-radius:12px; margin-left:auto;">
                        🔊 Listen
                    </button>
                </div>
            `;

            // If image url exists
            if (metadata.image_url) {
                toolsHTML += `
                    <div class="generated-image-card">
                        <img src="${metadata.image_url}" alt="AI Generated Image">
                        <div class="image-actions">
                            <span>Image output saved to disk</span>
                            <a href="${metadata.image_url}" download="orchestra_gen.png" class="image-download-btn">Download</a>
                        </div>
                    </div>
                `;
            }

            // If saved files list exists
            if (metadata.saved_files && metadata.saved_files.length > 0) {
                toolsHTML += `<div class="saved-files-list">`;
                metadata.saved_files.forEach(filepath => {
                    toolsHTML += `
                        <div class="saved-file-row">
                            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"></path><polyline points="17 21 17 13 7 13 7 21"></polyline><polyline points="7 3 7 8 15 8"></polyline></svg>
                            File saved: ${filepath}
                        </div>
                    `;
                });
                toolsHTML += `</div>`;
            }
        }

        let parsedContent = "";
        if (isTerminalCommand) {
            parsedContent = `
                <div class="terminal-card">
                    <div class="terminal-title">
                        <span>⚠️ Pending Terminal Command Execution</span>
                    </div>
                    <div class="terminal-reasoning">
                        <strong>Reasoning:</strong> ${commandReasoning}
                    </div>
                    <div class="terminal-cmd-block">
                        <code>${commandStr}</code>
                    </div>
                    <div class="terminal-actions">
                        <button class="terminal-btn approve" onclick="confirmTerminalCommand(this, '${commandStr}')">Run Command</button>
                        <button class="terminal-btn reject" onclick="rejectTerminalCommand(this)">Reject</button>
                    </div>
                </div>
            `;
        } else if (isSandboxCode) {
            const escapedCode = commandStr.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
            parsedContent = `
                <div class="terminal-card sandbox-card">
                    <div class="terminal-title">
                        <span>🐍 Pending Python Sandbox Execution</span>
                    </div>
                    <div class="terminal-reasoning">
                        <strong>Reasoning:</strong> ${commandReasoning}
                    </div>
                    <div class="terminal-cmd-block sandbox-code-block">
                        <pre><code>${escapedCode}</code></pre>
                    </div>
                    <div class="terminal-actions">
                        <button class="terminal-btn approve sandbox-btn" onclick="confirmSandboxCommand(this)">Run Python Script</button>
                        <button class="terminal-btn reject" onclick="rejectSandboxCommand(this)">Reject</button>
                    </div>
                </div>
            `;
        } else {
            parsedContent = parseMarkdown(text);
        }
        
        let optionsHTML = "";
        if (role === "assistant" && metadata && metadata.options && metadata.options.length > 0) {
            optionsHTML = `<div class="interactive-options">`;
            metadata.options.forEach(opt => {
                const safeVal = opt.value.replace(/'/g, "\\'");
                optionsHTML += `<button class="interactive-option-btn" onclick="window.sendOptionText('${safeVal}')">${opt.label}</button>`;
            });
            optionsHTML += `</div>`;
        }
        
        let actionsHTML = "";
        if (role === "assistant" && !isTerminalCommand && !isSandboxCode) {
            actionsHTML = `
                <div class="chat-bubble-actions">
                    <button class="bubble-action-btn copy-btn" onclick="copyBubbleText(this)" title="Copy Answer">
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
                            <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
                            <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
                        </svg>
                        Copy
                    </button>
                </div>
            `;
        }

        wrapper.innerHTML = `
            ${metadataHTML}
            <div class="chat-bubble">
                ${parsedContent}
                ${toolsHTML}
                ${optionsHTML}
                ${actionsHTML}
            </div>
        `;
        
        chatMessages.appendChild(wrapper);
        
        if (updateLocalState) {
            scrollToBottom();
            chatHistory.push({
                role: role,
                content: text,
                model_used: metadata ? metadata.model_used : "",
                provider: metadata ? metadata.provider_used : "",
                task_type: metadata ? metadata.task_type : "",
                timestamp: new Date().toISOString()
            });
        }
    }
    
    // Send option text back to chat
    window.sendOptionText = function(text) {
        if (userInput) {
            userInput.value = text;
            if (chatForm) chatForm.dispatchEvent(new Event("submit"));
        }
    };

    // Simple robust Regex Markdown Parser with syntax container
    function parseMarkdown(text) {
        // Safe escaping function
        const escapeHTML = str => str.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
        
        let html = text;

        // 1. Extract block code segments to prevent inline replacements inside codes
        const codeBlocks = [];
        html = html.replace(/```(\w*)\n([\s\S]*?)```/g, (match, lang, code) => {
            const index = codeBlocks.length;
            const escapedCode = escapeHTML(code.trim());
            const langLabel = lang || "code";
            
            codeBlocks.push(`
                <div class="code-block-container">
                    <div class="code-header">
                        <span>${langLabel.toUpperCase()}</span>
                        <button class="btn-copy-code" onclick="navigator.clipboard.writeText(this.parentNode.nextElementSibling.innerText); this.innerText='Copied!'; setTimeout(() => this.innerText='Copy', 2000);">Copy</button>
                    </div>
                    <pre><code>${escapedCode}</code></pre>
                </div>
            `);
            return `__CODE_BLOCK_PLACEHOLDER_${index}__`;
        });

        // Escaping normal HTML in text
        html = escapeHTML(html);

        // 2. Headings (###)
        html = html.replace(/^### (.*?)$/gm, "<h3>$1</h3>");
        html = html.replace(/^## (.*?)$/gm, "<h2>$1</h2>");
        html = html.replace(/^# (.*?)$/gm, "<h1>$1</h1>");

        // 3. Bold (**)
        html = html.replace(/\*\*(.*?)\*\*/g, "<strong>$1</strong>");

        // 4. Inline code (`)
        html = html.replace(/`(.*?)`/g, "<code>$1</code>");

        // 5. Bullet lists (- or *)
        let inList = false;
        const lines = html.split("\n");
        for (let i = 0; i < lines.length; i++) {
            if (lines[i].trim().startsWith("- ") || lines[i].trim().startsWith("* ")) {
                const cleanItem = lines[i].trim().substring(2);
                if (!inList) {
                    lines[i] = "<ul><li>" + cleanItem + "</li>";
                    inList = true;
                } else {
                    lines[i] = "<li>" + cleanItem + "</li>";
                }
            } else {
                if (inList) {
                    lines[i-1] = lines[i-1] + "</ul>";
                    inList = false;
                }
            }
        }
        if (inList) {
            lines[lines.length - 1] = lines[lines.length - 1] + "</ul>";
        }
        html = lines.join("\n");

        // 6. Restore block code segments
        codeBlocks.forEach((blockHTML, index) => {
            html = html.replace(`__CODE_BLOCK_PLACEHOLDER_${index}__`, blockHTML);
        });

        // 7. Linebreaks to <br> (excluding inside blocks)
        html = html.split("\n").map(line => {
            if (line.includes("<div") || line.includes("<pre") || line.includes("<code") || line.includes("</pre") || line.includes("</div") || line.includes("<li>") || line.includes("<ul>") || line.includes("</ul>")) {
                return line;
            }
            return line + "<br>";
        }).join("\n");

        return html;
    }

    // --- Robot Mascot Interaction (Optional Window Widget) ---
    const robotMascot = document.getElementById("robot-mascot");
    const mascotCommandWindow = document.getElementById("mascot-command-window");
    const mascotCloseBtn = document.getElementById("mascot-close-btn");
    const mascotSubmitBtn = document.getElementById("mascot-submit-btn");
    const mascotInput = document.getElementById("mascot-input");

    // Toggle mascot quick command window
    if (robotMascot && mascotCommandWindow) {
        robotMascot.addEventListener("click", () => {
            mascotCommandWindow.classList.toggle("hidden");
            if (!mascotCommandWindow.classList.contains("hidden") && mascotInput) {
                mascotInput.focus();
            }
        });
    }

    // Close mascot window
    if (mascotCloseBtn && mascotCommandWindow) {
        mascotCloseBtn.addEventListener("click", (e) => {
            e.stopPropagation();
            mascotCommandWindow.classList.add("hidden");
        });
    }

    // Submit quick command from mascot
    const submitMascotCommand = async () => {
        if (!mascotInput) return;
        const text = mascotInput.value.trim();
        if (!text) return;

        mascotInput.value = "";
        if (mascotCommandWindow) mascotCommandWindow.classList.add("hidden");

        // Display user bubble in chat
        appendMessageBubble("user", text);
        if (welcomeScreen) welcomeScreen.classList.add("hidden");

        // Animate bot to listening state
        if (robotMascot) robotMascot.className = "robot-mascot listening";
        showLoader("DARKI parsing command...");

        try {
            const response = await fetch("/api/chat", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    prompt: text,
                    provider_override: activeOverrideProvider
                })
            });

            if (!response.ok) {
                const errData = await response.json();
                throw new Error(errData.detail || "Server error occurred");
            }

            const data = await response.json();
            hideLoader();

            // Check for API key warning notice
            if (data.api_alert) {
                showApiAlertBanner(data.api_alert);
            }

            // Display assistant response
            appendMessageBubble("assistant", data.content, data);

            // Animate bot to success state
            if (robotMascot) {
                robotMascot.className = "robot-mascot success";
                setTimeout(() => {
                    if (robotMascot) robotMascot.className = "robot-mascot";
                }, 2500);
            }

        } catch (error) {
            hideLoader();
            appendMessageBubble("assistant", `❌ **Error:** ${error.message}. Please verify your API keys are configured and try again.`);
            
            // Animate bot to error state
            if (robotMascot) {
                robotMascot.className = "robot-mascot error";
                setTimeout(() => {
                    if (robotMascot) robotMascot.className = "robot-mascot";
                }, 2500);
            }
        }
    };

    if (mascotSubmitBtn) mascotSubmitBtn.addEventListener("click", submitMascotCommand);
    if (mascotInput) {
        mascotInput.addEventListener("keydown", (e) => {
            if (e.key === "Enter") {
                submitMascotCommand();
            }
        });
    }

    // --- Global Window Helpers (TTS & Terminal execution) ---
    
    // Text-to-Speech (TTS)
    let currentUtterance = null;
    window.toggleReadAloud = (button) => {
        if (window.speechSynthesis.speaking) {
            window.speechSynthesis.cancel();
            if (currentUtterance && currentUtterance.button === button) {
                button.innerHTML = "🔊 Listen";
                currentUtterance = null;
                return;
            }
        }

        const bubbleWrapper = button.closest(".chat-bubble-wrapper");
        const bubble = bubbleWrapper.querySelector(".chat-bubble");
        
        // Extract clean text (removing copy blocks and pending commands)
        let cleanText = bubble.innerText;
        cleanText = cleanText.replace(/COPY\n/g, "");
        
        // Strip out pending terminal command block text if present
        if (cleanText.includes("Pending Terminal Command Execution")) {
            cleanText = "This response is a pending terminal command awaiting your execution approval.";
        }

        const utterance = new SpeechSynthesisUtterance(cleanText);
        utterance.button = button;

        utterance.onend = () => {
            button.innerHTML = "🔊 Listen";
            currentUtterance = null;
        };

        utterance.onerror = () => {
            button.innerHTML = "🔊 Listen";
            currentUtterance = null;
        };

        button.innerHTML = "⏹ Stop";
        currentUtterance = utterance;
        window.speechSynthesis.speak(utterance);
    };

    // Review & Proceed Command Executor
    window.confirmTerminalCommand = async (button, command) => {
        button.disabled = true;
        button.innerText = "Running...";
        button.nextElementSibling.disabled = true;
        
        // Animate mascot to listening state if present
        const mascot = document.getElementById("robot-mascot");
        if (mascot) mascot.className = "robot-mascot listening";
        
        try {
            const response = await fetch("/api/terminal/execute", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ command })
            });
            
            const data = await response.json();
            
            // Remove button panel and append status
            const actionsDiv = button.parentNode;
            if (data.success) {
                actionsDiv.innerHTML = `<span style="color:var(--accent-green)">✓ Executed successfully</span>`;
                if (mascot) {
                    mascot.className = "robot-mascot success";
                    setTimeout(() => { if (mascot) mascot.className = "robot-mascot"; }, 2000);
                }
            } else {
                actionsDiv.innerHTML = `<span style="color:red">✗ Failed to execute</span>`;
                if (mascot) {
                    mascot.className = "robot-mascot error";
                    setTimeout(() => { if (mascot) mascot.className = "robot-mascot"; }, 2000);
                }
            }
            
            // Append response output bubble
            appendMessageBubble("assistant", data.formatted_output, {
                task_type: "system_command",
                model_used: "System Shell",
                provider_used: "localhost",
                latency_ms: 0,
                used_fallback: false
            }, true);
            
        } catch (error) {
            button.innerText = "Error";
            console.error(error);
            if (mascot) {
                mascot.className = "robot-mascot error";
                setTimeout(() => { if (mascot) mascot.className = "robot-mascot"; }, 2000);
            }
        }
    };

    window.rejectTerminalCommand = (button) => {
        button.disabled = true;
        button.previousElementSibling.disabled = true;
        button.parentNode.innerHTML = `<span style="color:var(--text-disabled)">✗ Command rejected by user</span>`;
    };

    window.confirmSandboxCommand = async (button) => {
        const card = button.closest(".sandbox-card");
        const code = card.querySelector(".sandbox-code-block pre code").innerText;
        
        button.disabled = true;
        button.innerText = "Executing...";
        button.nextElementSibling.disabled = true;
        
        const mascot = document.getElementById("robot-mascot");
        if (mascot) mascot.className = "robot-mascot listening";
        
        try {
            const response = await fetch("/api/sandbox/execute", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ code })
            });
            
            const data = await response.json();
            const actionsDiv = button.parentNode;
            
            if (data.success) {
                actionsDiv.innerHTML = `<span style="color:var(--accent-green)">✓ Executed successfully</span>`;
                if (mascot) {
                    mascot.className = "robot-mascot success";
                    setTimeout(() => { if (mascot) mascot.className = "robot-mascot"; }, 2000);
                }
            } else {
                actionsDiv.innerHTML = `<span style="color:red">✗ Execution failed</span>`;
                if (mascot) {
                    mascot.className = "robot-mascot error";
                    setTimeout(() => { if (mascot) mascot.className = "robot-mascot"; }, 2000);
                }
            }
            
            appendMessageBubble("assistant", data.formatted_output, {
                task_type: "system_command",
                model_used: "Python Sandbox",
                provider_used: "localhost",
                latency_ms: 0,
                used_fallback: false
            }, true);
            
        } catch (error) {
            button.innerText = "Error";
            console.error(error);
            mascot.className = "robot-mascot error";
            setTimeout(() => mascot.className = "robot-mascot", 2000);
        }
    };

    window.rejectSandboxCommand = (button) => {
        button.disabled = true;
        button.previousElementSibling.disabled = true;
        button.parentNode.innerHTML = `<span style="color:var(--text-disabled)">✗ Execution rejected by user</span>`;
    };

    window.copyBubbleText = (btn) => {
        const bubble = btn.closest(".chat-bubble");
        const clone = bubble.cloneNode(true);
        
        // Remove actions container
        const actionsDiv = clone.querySelector(".chat-bubble-actions");
        if (actionsDiv) actionsDiv.remove();
        
        // Remove image cards or saved lists
        const imgCard = clone.querySelector(".generated-image-card");
        if (imgCard) imgCard.remove();
        const filesList = clone.querySelector(".saved-files-list");
        if (filesList) filesList.remove();
        
        const text = clone.innerText.trim();
        
        navigator.clipboard.writeText(text).then(() => {
            const originalHTML = btn.innerHTML;
            btn.innerHTML = `
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" style="color:var(--accent-green)">
                    <polyline points="20 6 9 17 4 12"></polyline>
                </svg>
                Copied!
            `;
            btn.classList.add("copied");
            setTimeout(() => {
                btn.innerHTML = originalHTML;
                btn.classList.remove("copied");
            }, 2000);
        }).catch(err => {
            console.error("Failed to copy text: ", err);
        });
    };

    // --- Speech Recognition & Voice Activation ("Hey DARKI") ---
    let wakeWordRecognition = null;
    let isWakeWordListening = false;
    let manualRecognition = null;
    let isManualListening = false;

    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    const voiceToggleBtn = document.getElementById("voice-toggle-btn");
    const micBtn = document.getElementById("mic-btn");
    const mascotMicBtn = document.getElementById("mascot-mic-btn");

    if (SpeechRecognition) {
        // 1. Manual Dictation setup
        manualRecognition = new SpeechRecognition();
        manualRecognition.continuous = false;
        manualRecognition.interimResults = false;
        manualRecognition.lang = 'en-US';

        // 2. Wake-word continuous listening setup
        wakeWordRecognition = new SpeechRecognition();
        wakeWordRecognition.continuous = true;
        wakeWordRecognition.interimResults = true;
        wakeWordRecognition.lang = 'en-US';

        // Synthesise audio wake chime
        function playWakeChime() {
            try {
                const AudioContext = window.AudioContext || window.webkitAudioContext;
                if (!AudioContext) return;
                const ctx = new AudioContext();
                
                const osc = ctx.createOscillator();
                const gain = ctx.createGain();
                osc.type = "sine";
                osc.frequency.setValueAtTime(523.25, ctx.currentTime); // C5
                osc.frequency.exponentialRampToValueAtTime(783.99, ctx.currentTime + 0.15); // G5
                
                gain.gain.setValueAtTime(0.08, ctx.currentTime);
                gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.25);
                
                osc.connect(gain);
                gain.connect(ctx.destination);
                
                osc.start();
                osc.stop(ctx.currentTime + 0.25);
            } catch (err) {
                console.log("AudioContext failed:", err);
            }
        }

        // Toggle manual push-to-talk dictation
        function toggleManualDictation(inputElement, buttonElement) {
            if (isManualListening) {
                manualRecognition.stop();
                return;
            }

            if (isWakeWordListening) {
                wakeWordRecognition.stop();
            }

            buttonElement.classList.add("recording");
            isManualListening = true;

            manualRecognition.onresult = (event) => {
                const transcript = event.results[0][0].transcript;
                inputElement.value = transcript;
                inputElement.focus();
            };

            manualRecognition.onend = () => {
                buttonElement.classList.remove("recording");
                isManualListening = false;
                
                // Restart wake word background listening if enabled
                if (isWakeWordListening) {
                    try { wakeWordRecognition.start(); } catch(e){}
                }
            };

            manualRecognition.onerror = (err) => {
                console.error("Manual STT error:", err.error);
                buttonElement.classList.remove("recording");
                isManualListening = false;
                
                if (isWakeWordListening) {
                    try { wakeWordRecognition.start(); } catch(e){}
                }
            };

            manualRecognition.start();
        }

        if (micBtn) {
            micBtn.addEventListener("click", () => {
                toggleManualDictation(userInput, micBtn);
            });
        }

        if (mascotMicBtn) {
            mascotMicBtn.addEventListener("click", () => {
                toggleManualDictation(mascotInput, mascotMicBtn);
            });
        }

        // Wake word result parsing
        wakeWordRecognition.onresult = (event) => {
            let transcript = "";
            for (let i = event.resultIndex; i < event.results.length; ++i) {
                transcript += event.results[i][0].transcript;
            }
            
            transcript = transcript.toLowerCase().trim();
            console.log("[Wake Word Monitor]:", transcript);

            const triggers = ["darki", "hey darki", "hi darki", "okay darki", "ok darki", "hey ducky", "hey docky"];
            let triggered = false;
            let query = "";

            for (const t of triggers) {
                if (transcript.includes(t)) {
                    triggered = true;
                    const idx = transcript.lastIndexOf(t);
                    query = transcript.substring(idx + t.length).trim();
                    break;
                }
            }

            // Trigger action if query exists following the wake word
            if (triggered && query.length > 3) {
                wakeWordRecognition.stop(); // Stop listening during process
                playWakeChime();
                
                // Wake up Mascot widget if present
                const mascot = document.getElementById("robot-mascot");
                if (mascot) mascot.className = "robot-mascot listening";

                userInput.value = query;
                
                // Trigger form submission after brief visual confirmation
                setTimeout(() => {
                    chatForm.dispatchEvent(new Event("submit"));
                }, 800);
            }
        };

        wakeWordRecognition.onend = () => {
            // Restart automatically if toggled ON and manual dictation is not active
            if (isWakeWordListening && !isManualListening) {
                try { wakeWordRecognition.start(); } catch(e){}
            }
        };

        wakeWordRecognition.onerror = (event) => {
            if (event.error !== 'no-speech') {
                console.warn("[Wake Word Engine Error]:", event.error);
            }
        };

        // Toggle background "Hey DARKI" wake word listener
        if (voiceToggleBtn) {
            voiceToggleBtn.addEventListener("click", () => {
                if (isWakeWordListening) {
                    isWakeWordListening = false;
                    wakeWordRecognition.stop();
                    voiceToggleBtn.classList.remove("active");
                    voiceToggleBtn.title = "Hey DARKI: OFF";
                } else {
                    isWakeWordListening = true;
                    voiceToggleBtn.classList.add("active");
                    voiceToggleBtn.title = "Hey DARKI: ON";
                    try {
                        wakeWordRecognition.start();
                        playWakeChime();
                    } catch(e) {
                        console.error("Failed to start wake word engine:", e);
                    }
                }
            });
        }
    } else {
        // Fallback for unsupported browsers
        if (voiceToggleBtn) voiceToggleBtn.style.display = "none";
        if (micBtn) micBtn.style.display = "none";
        if (mascotMicBtn) mascotMicBtn.style.display = "none";
        console.warn("SpeechRecognition API is not supported in this browser environment.");
    }

    // ============================================
    // JARVIS Telemetry Dashboard — live system metrics
    // ============================================
    async function updateTelemetry() {
        try {
            const [teleRes, windowRes] = await Promise.all([
                fetch("/api/telemetry").then(r => r.json()).catch(() => null),
                fetch("/api/context/active_window").then(r => r.json()).catch(() => null),
            ]);

            if (teleRes && teleRes.success) {
                const t = teleRes.telemetry;

                // CPU
                const cpuBar = document.getElementById("tele-cpu-bar");
                const cpuVal = document.getElementById("tele-cpu");
                if (cpuBar && cpuVal) {
                    cpuBar.style.width = t.cpu_percent + "%";
                    cpuBar.classList.toggle("high", t.cpu_percent > 80);
                    cpuVal.textContent = t.cpu_percent + "%";
                }

                // RAM
                const ramBar = document.getElementById("tele-ram-bar");
                const ramVal = document.getElementById("tele-ram");
                if (ramBar && ramVal) {
                    ramBar.style.width = t.ram_percent + "%";
                    ramBar.classList.toggle("high", t.ram_percent > 85);
                    ramVal.textContent = t.ram_percent + "%";
                }

                // Disk
                const diskBar = document.getElementById("tele-disk-bar");
                const diskVal = document.getElementById("tele-disk");
                if (diskBar && diskVal) {
                    diskBar.style.width = t.disk_percent + "%";
                    diskBar.classList.toggle("high", t.disk_percent > 90);
                    diskVal.textContent = t.disk_percent + "%";
                }

                // Battery
                const batBar = document.getElementById("tele-bat-bar");
                const batVal = document.getElementById("tele-bat");
                if (batBar && batVal && t.battery_percent !== null) {
                    batBar.style.width = t.battery_percent + "%";
                    batBar.classList.toggle("low", t.battery_percent < 20);
                    let batText = t.battery_percent + "%";
                    if (t.battery_plugged) batText += " ⚡";
                    batVal.textContent = batText;
                }
            }

            // Active window
            if (windowRes && windowRes.success) {
                const windowTitle = document.getElementById("tele-window-title");
                if (windowTitle) {
                    let title = windowRes.window_title || "--";
                    if (title.length > 35) title = title.substring(0, 35) + "…";
                    windowTitle.textContent = title;
                    windowTitle.title = windowRes.window_title;
                }
            }
        } catch (e) {
            // Silently ignore telemetry errors
        }
    }

    // Poll telemetry every 5 seconds
    updateTelemetry();
    setInterval(updateTelemetry, 5000);
});
