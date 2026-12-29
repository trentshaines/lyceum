import { App, Plugin, PluginSettingTab, Setting, TAbstractFile, WorkspaceLeaf } from "obsidian";
import { DEFAULT_SETTINGS, type LayoutMode, type LyceumPluginSettings } from "./types";
import { LYCEUM_GRAPH_VIEW, LyceumGraphView } from "./view";

export default class LyceumPlugin extends Plugin {
  settings: LyceumPluginSettings = { ...DEFAULT_SETTINGS };
  private refreshTimer: number | null = null;

  async onload(): Promise<void> {
    await this.loadSettings();

    this.registerView(LYCEUM_GRAPH_VIEW, (leaf: WorkspaceLeaf) => new LyceumGraphView(leaf, this));

    this.addRibbonIcon("git-fork", "Open Lyceum Skill Graph", () => {
      void this.activateView();
    });

    this.addCommand({
      id: "open-skill-graph",
      name: "Open Skill Graph",
      callback: () => {
        void this.activateView();
      },
    });

    this.addSettingTab(new LyceumSettingTab(this.app, this));

    // Live auto-refresh whenever files inside Learning/ change (e.g., from CLI `lyceum record`)
    const onVaultChange = (file: TAbstractFile) => {
      const prefix = `${this.settings.learningDir.replace(/\/+$/, "")}/`;
      if (file.path.startsWith(prefix)) {
        this.scheduleRefresh();
      }
    };
    this.registerEvent(this.app.vault.on("modify", onVaultChange));
    this.registerEvent(this.app.vault.on("create", onVaultChange));
    this.registerEvent(this.app.vault.on("delete", onVaultChange));
    this.registerEvent(this.app.vault.on("rename", onVaultChange));
    this.registerEvent(
      this.app.metadataCache.on("changed", (file) => {
        const prefix = `${this.settings.learningDir.replace(/\/+$/, "")}/Skills/`;
        if (file.path.startsWith(prefix)) {
          this.scheduleRefresh();
        }
      })
    );
    // Also catch non-.md files (e.g., Learning/events.jsonl) written by CLI or Obsidian Sync
    this.registerEvent(
      (this.app.vault as unknown as { on: (name: string, cb: (path: string) => void) => ReturnType<Plugin["registerEvent"]> extends void ? never : never }).on
        ? this.app.vault.on("raw" as never, ((path: string) => {
            const prefix = `${this.settings.learningDir.replace(/\/+$/, "")}/`;
            if (typeof path === "string" && path.startsWith(prefix)) {
              this.scheduleRefresh();
            }
          }) as never)
        : this.app.vault.on("modify", onVaultChange)
    );
    // Refresh cleanly when switching back to Obsidian after drilling in terminal
    this.registerDomEvent(window, "focus", () => {
      this.scheduleRefresh();
    });
  }

  onunload(): void {
    if (this.refreshTimer !== null) {
      window.clearTimeout(this.refreshTimer);
      this.refreshTimer = null;
    }
  }

  private scheduleRefresh(): void {
    if (this.refreshTimer !== null) {
      window.clearTimeout(this.refreshTimer);
    }
    this.refreshTimer = window.setTimeout(() => {
      this.refreshTimer = null;
      for (const leaf of this.app.workspace.getLeavesOfType(LYCEUM_GRAPH_VIEW)) {
        if (leaf.view instanceof LyceumGraphView) {
          void leaf.view.reloadData(false);
        }
      }
    }, 300);
  }

  async activateView(): Promise<void> {
    const { workspace } = this.app;
    let leaf = workspace.getLeavesOfType(LYCEUM_GRAPH_VIEW)[0];
    if (!leaf) {
      leaf = workspace.getLeaf("tab");
      await leaf.setViewState({ type: LYCEUM_GRAPH_VIEW, active: true });
    }
    workspace.revealLeaf(leaf);
  }

  async loadSettings(): Promise<void> {
    this.settings = Object.assign({}, DEFAULT_SETTINGS, await this.loadData());
  }

  async saveSettings(): Promise<void> {
    await this.saveData(this.settings);
    this.scheduleRefresh();
  }
}

class LyceumSettingTab extends PluginSettingTab {
  plugin: LyceumPlugin;

  constructor(app: App, plugin: LyceumPlugin) {
    super(app, plugin);
    this.plugin = plugin;
  }

  display(): void {
    const { containerEl } = this;
    containerEl.empty();
    containerEl.createEl("h2", { text: "Lyceum Skill Graph" });

    new Setting(containerEl)
      .setName("Learning folder")
      .setDesc("Vault-relative path containing Skills/ and events.jsonl.")
      .addText((text) =>
        text
          .setPlaceholder("Learning")
          .setValue(this.plugin.settings.learningDir)
          .onChange(async (val) => {
            this.plugin.settings.learningDir = val.trim() || "Learning";
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("Default layout")
      .setDesc("Non-hierarchical force graph or layered prerequisite DAG.")
      .addDropdown((dd) =>
        dd
          .addOption("force", "Graph (non-hierarchical)")
          .addOption("layered", "Layered DAG")
          .setValue(this.plugin.settings.defaultLayout)
          .onChange(async (val) => {
            this.plugin.settings.defaultLayout = val as LayoutMode;
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("Show subskill progress rings")
      .setDesc("Display fractional subskill completion around each skill node.")
      .addToggle((toggle) =>
        toggle
          .setValue(this.plugin.settings.showSubskillRings)
          .onChange(async (val) => {
            this.plugin.settings.showSubskillRings = val;
            await this.plugin.saveSettings();
          })
      );
  }
}
