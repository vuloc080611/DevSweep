class Devsweep < Formula
  include Language::Python::Virtualenv

  desc "Scan and safely clean developer build artifacts, caches, and unused Docker resources"
  homepage "https://github.com/vuloc080611/DevSweep"
  url "https://files.pythonhosted.org/packages/2b/6d/b2552c069f63228958992f6a0c980ab49ef44850cd707447b786bd4907da/devsweep_cli-1.2.0.tar.gz"
  sha256 "95a5d896a331bbd0e621e35fa0503aa77017cf06fa1e5374b91c7490ed613c48"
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
