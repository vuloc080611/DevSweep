class Devsweep < Formula
  include Language::Python::Virtualenv

  desc "Scan and safely clean developer build artifacts, caches, and unused Docker resources"
  homepage "https://github.com/vuloc080611/DevSweep"
  url "https://files.pythonhosted.org/packages/69/f3/80effb465bf48a238f6f687cda813479e7585eaab26a34dd66f4cb40449a/devsweep_cli-1.1.0.tar.gz"
  sha256 "53ccde962842712702f860eb155d0196d18dcaf977efe390b22f27ee4752ee28"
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
