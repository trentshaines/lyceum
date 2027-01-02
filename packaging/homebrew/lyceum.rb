class Lyceum < Formula
  include Language::Python::Virtualenv

  desc "Personal school you build over time with your AI agent and Obsidian"
  homepage "https://github.com/trentshaines/lyceum"
  url "__URL__"
  sha256 "__SHA256__"
  license "MIT"

  depends_on "python@3.12"

  def install
    virtualenv_install_with_resources
  end

  def caveats
    <<~EOS
      Built-in Lyceum policies update automatically with every upgrade.
      Your installed agent skills and Obsidian plugin auto-sync on the next `lyceum` command
      (or run `lyceum upgrade --sync-only` anytime).
    EOS
  end

  test do
    assert_match version.to_s, shell_output("#{bin}/lyceum --version")
  end
end
