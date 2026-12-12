class Devsweep < Formula
  include Language::Python::Virtualenv

  desc "Scan and safely clean developer build artifacts, caches, and unused Docker resources"
  homepage "https://github.com/vuloc080611/DevSweep"
  url "https://files.pythonhosted.org/packages/17/bc/e9610d04092a4c8c2f5cc1d00ddda0aa8a33feec2d42c9395b0ea772fca5/devsweep_cli-1.0.0.tar.gz"
  sha256 "249508beaaf0e894fc3abd8448b3a9be96ce1e15b4480266b5677bb889dd4d45"
  license "MIT"

  depends_on "python@3.13"

  # Add a pinned `resource` block for every runtime dependency with:
  #
  #   brew update-python-resources packaging/homebrew/devsweep.rb
  #
  # That fills in rich, markdown-it-py, mdurl, pygments, typer, click,
  # typing-extensions and shellingham, each with its own URL and sha256.

  def install
    virtualenv_install_with_resources
  end

  test do
    assert_match "DevSweep v#{version}", shell_output("#{bin}/devsweep --version")
  end
end
