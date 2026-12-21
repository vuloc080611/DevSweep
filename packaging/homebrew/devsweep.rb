class Devsweep < Formula
  include Language::Python::Virtualenv

  desc "Scan and safely clean developer build artifacts, caches, and unused Docker resources"
  homepage "https://github.com/vuloc080611/DevSweep"
  url "https://files.pythonhosted.org/packages/37/22/422b6b239d86b0414cdc3c9967db139d6b06fb10869634ed9c3eba867298/devsweep_cli-1.3.0.tar.gz"
  sha256 "24b372ead6087ff8af100b16ae8b7d486a817555cafc2799190cfb7774d97bf6"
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
