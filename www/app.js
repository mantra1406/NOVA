const modules = {
    "/arcade": {
        number: "MODULE 01",
        icon: "🎮",
        title: "NOVA Arcade",
        description: "Your personal space for games and interactive experiences.",
        status: "AVAILABLE",
        contentTitle: "Play. Explore. Challenge.",
        heading: "The NOVA Arcade is coming.",
        content: "This space will host lightweight games and interactive experiences running directly through your browser.",
        symbol: "🎮"
    },

    "/ai": {
        number: "MODULE 02",
        icon: "✦",
        title: "AI Lab",
        description: "Experiment with logic, algorithms and intelligent tools.",
        status: "COMING SOON",
        contentTitle: "Explore artificial intelligence.",
        heading: "Your AI workspace is being prepared.",
        content: "Future features will include rule-based assistants, decision-making experiments and lightweight AI demonstrations.",
        symbol: "✦"
    },

    "/community": {
        number: "MODULE 03",
        icon: "◉",
        title: "Community",
        description: "Open chat for everyone on the NOVA network.",
        status: "AVAILABLE",
        contentTitle: "Connect with NOVA.",
        heading: "Your community starts here.",
        content: "This module will provide local user profiles, communication and community features.",
        symbol: "◉"
    },

    "/network": {
        number: "MODULE 04",
        icon: "⌘",
        title: "Network",
        description: "Explore the NOVA wireless network environment.",
        status: "AVAILABLE",
        contentTitle: "NOVA network information.",
        heading: "Your local network is active.",
        content: "NOVA is broadcasting its own Wi-Fi access point. Connect to the NOVA network to access this website.",
        symbol: "⌘"
    },

    "/files": {
        number: "MODULE 05",
        icon: "▤",
        title: "File Space",
        description: "Your personal local file storage environment.",
        status: "AVAILABLE",
        contentTitle: "Your digital storage.",
        heading: "Browse and download local files.",
        content: "Public users can list and download files. The administrator manages uploads and deletion.",
        symbol: "▤"
    },

    "/system": {
        number: "MODULE 06",
        icon: "⚙",
        title: "System Monitor",
        description: "Monitor NOVA device information and performance.",
        status: "AVAILABLE",
        contentTitle: "Live ESP32 information.",
        heading: "NOVA system overview.",
        content: "Check available memory and device uptime using the live information displayed below.",
        symbol: "⚙"
    }
};


async function updateSystemStatus() {
    const ram = document.getElementById("ram");
    const uptime = document.getElementById("uptime");

    if (!ram || !uptime) return;

    try {
        const response = await fetch("/api/status");
        const data = await response.json();

        ram.textContent =
            Math.round(data.free_ram / 1024) + " KB";

        const seconds = Math.floor(data.uptime_ms / 1000);
        const minutes = Math.floor(seconds / 60);
        const hours = Math.floor(minutes / 60);

        uptime.textContent =
            hours + "h " + (minutes % 60) + "m";

    } catch (error) {
        ram.textContent = "Offline";
        uptime.textContent = "--";
    }
}


function loadModulePage() {
    const module = modules[window.location.pathname];

    if (!module) return;

    document.title = "NOVA | " + module.title;

    document.getElementById("module-number").textContent =
        module.number;

    document.getElementById("module-icon").textContent =
        module.icon;

    document.getElementById("module-title").textContent =
        module.title;

    document.getElementById("module-description").textContent =
        module.description;

    document.getElementById("module-status").textContent =
        module.status;

    document.getElementById("content-title").textContent =
        module.contentTitle;

    document.getElementById("content-heading").textContent =
        module.heading;

    document.getElementById("content-description").textContent =
        module.content;

    document.getElementById("content-symbol").textContent =
        module.symbol;

    document.getElementById("content-status").textContent =
        module.status;
}


loadModulePage();
updateSystemStatus();
setInterval(updateSystemStatus, 10000);
async function updateModuleVisibility() {
    try {
        const response = await fetch("/api/modules");
        const data = await response.json();

        if (!response.ok || !data.success) return;

        const paths = {
            arcade: "/arcade",
            ai: "/ai",
            community: "/community",
            network: "/network",
            files: "/files",
            system: "/system"
        };

        Object.keys(paths).forEach(name => {
            const elements = document.querySelectorAll(
                'a[href="' + paths[name] + '"]'
            );

            elements.forEach(element => {
                element.style.display =
                    data.modules[name] ? "" : "none";
            });
        });

    } catch (error) {
        console.log("Module visibility unavailable.");
    }
}

updateModuleVisibility();