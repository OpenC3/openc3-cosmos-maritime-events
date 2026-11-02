# encoding: ascii-8bit

# Create the overall gemspec
Gem::Specification.new do |s|
  s.name = 'openc3-cosmos-maritime-events'
  s.summary = 'OpenC3 COSMOS ship AIS data from aisstream.io'
  s.description = <<-EOF
    Receives live ship Automatic Identification System (AIS) position and
    static data from the aisstream.io WebSocket API as COSMOS telemetry.
  EOF
  s.licenses = 'MIT'
  s.authors = ['OpenC3, Inc.']
  s.email = ['support@openc3.com']
  s.homepage = 'https://github.com/OpenC3/openc3-cosmos-maritime-events'
  s.platform = Gem::Platform::RUBY
  s.required_ruby_version = '>= 3.0'

  if ENV['VERSION']
    s.version = ENV['VERSION'].dup
  else
    time = Time.now.strftime("%Y%m%d%H%M%S")
    s.version = '0.0.0' + ".#{time}"
  end
  # pyproject.toml and uv.lock must be in the gem for COSMOS to install the
  # plugin's python dependencies: install only sees files the gem contains.
  # Globbed rather than listed so the gem still builds before `uv lock` is run.
  s.files = Dir.glob("{targets,lib,public,tools,microservices}/**/*") + %w(Rakefile README.md LICENSE.md plugin.txt) + Dir.glob("{pyproject.toml,uv.lock}")
  # Running tests or scripts locally writes bytecode next to the source; keep it out of the gem.
  s.files = s.files.reject { |file| file.include?('__pycache__') }

  s.metadata = {
    # These fields are used when you submit your plugin to the OpenC3 Store at store.openc3.com
    # See this help page for more detail: https://store.openc3.com/help/guidelines
    "source_code_uri" => "https://github.com/OpenC3/openc3-cosmos-maritime-events",
    "openc3_store_title" => "Maritime Events",
    "openc3_store_description" => "Live ship AIS positions and voyage data from aisstream.io as COSMOS telemetry.",
    "openc3_store_keywords" => "ais, ship, maritime, vessel, tracking, aisstream",
    "openc3_store_image" => "public/store_img.png",
    "openc3_cosmos_minimum_version" => "6.0.0", # OPTIONAL
    "openc3_store_access_type" => "public" # OPTIONAL
  }
end
