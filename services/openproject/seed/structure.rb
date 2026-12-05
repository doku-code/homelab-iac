# frozen_string_literal: true

# What API v3 cannot create, from services/openproject/structure.yaml (TASK-094; guide:
# docs/guides/openproject-structure.md "Seed"): statuses, types, project roles with their permissions, workflows
# and the work package custom fields. Run once by the lead in the OpenProject web pod with the Rails runner, the
# administration interface OpenProject documents for that ("Process control": docs/installation-and-operations/
# operation/control/README.md at v18.0.1, "Launch an interactive console to directly interact with the underlying
# Ruby on Rails application", with the Kubernetes form `kubectl exec ... bundle exec rails console`):
#
#   kubectl -n openproject cp services/openproject/structure.yaml <web pod>:/tmp/structure.yaml
#   kubectl -n openproject cp services/openproject/seed/structure.rb <web pod>:/tmp/structure.rb
#   kubectl -n openproject exec <web pod> -- bash -c \
#     'SEED_DRY_RUN=1 RAILS_ENV=production bundle exec rails runner /tmp/structure.rb /tmp/structure.yaml'
#   (then the same without SEED_DRY_RUN to write)
#
# Through the application's models only (no SQL). Idempotent: an object that exists with the configured name is
# found, never changed; one that differs is reported (DIFFERS) and the run exits 1 — the lead decides, and
# `make openproject-structure-plan` refuses to go on while it differs. Touches nothing but the objects named in
# the file: no account, no access key, no setting. Side effect of OpenProject's own model: making Backlog the
# default status unmarks the previous default (Status#unmark_old_default_value).
# SEED_DRY_RUN=1 runs everything inside a transaction that is rolled back and prints what would be created.

require "yaml"

EXPECTED_VERSION = "18.0.1"
FORMAT = "homelab-iac-openproject-structure/1"

unless OpenProject::VERSION.to_s == EXPECTED_VERSION
  abort "refused: written for OpenProject #{EXPECTED_VERSION}, this is #{OpenProject::VERSION}; review the seed first"
end
path = ARGV[0] || ENV.fetch("STRUCTURE", nil)
abort "usage: rails runner structure.rb <path of structure.yaml>" unless path && File.file?(path)
CONFIG = YAML.safe_load_file(path)
abort "refused: #{path} is not #{FORMAT}" unless CONFIG["format"] == FORMAT
DRY_RUN = ENV["SEED_DRY_RUN"] == "1"

$differences = []

def say(kind, name, state)
  puts format("%-10s %s: %s", kind, name, state)
end

def differs(kind, name, what)
  $differences << "#{kind} #{name}: #{what}"
  say(kind, name, "DIFFERS #{what}")
end

def named(model, name)
  model.where("LOWER(name) = ?", name.downcase).first
end

def default_color
  Color.find_by(name: "blue-2") || Color.order(:id).first
end

def seed_statuses
  CONFIG["statuses"].map do |spec|
    status = named(Status, spec["name"])
    if status
      wanted = { category: spec["category"], is_default: spec["default"] == true,
                 excluded_from_totals: spec["excluded_from_totals"] == true }
      wrong = wanted.reject { |key, value| status.public_send(key).to_s == value.to_s }
      wrong.empty? ? say("status", spec["name"], "found") : differs("status", spec["name"], wrong.keys.join(", "))
    else
      status = Status.create!(name: spec["name"], category: spec["category"], is_default: spec["default"] == true,
                              excluded_from_totals: spec["excluded_from_totals"] == true, default_done_ratio: 0,
                              color: default_color)
      say("status", spec["name"], "created")
    end
    status
  end
end

def seed_types
  reuse = CONFIG["types"]["reuse"]
  (reuse + CONFIG["types"]["add"]).map do |name|
    type = named(Type, name)
    if type
      say("type", name, reuse.include?(name) ? "found (seeded by OpenProject, reused)" : "found")
    elsif reuse.include?(name)
      differs("type", name, "missing: it should have been seeded by OpenProject's standard data")
      next
    else
      type = Type.create!(name:, is_in_roadmap: true, color: default_color)
      say("type", name, "created")
    end
    variant = type.default_variant
    unless variant.enabled_in_new_projects?
      variant.update!(enabled_in_new_projects: true)
      say("type", name, "enabled in new projects")
    end
    type
  end.compact
end

def role_permissions(spec)
  return OpenProject::AccessControl.project_permissions.map(&:name).map(&:to_sym).uniq.sort if spec["permissions"] == "all"

  known = OpenProject::AccessControl.permissions.map(&:name).map(&:to_sym)
  unknown = spec["permissions"].map(&:to_sym) - known
  abort "refused: unknown permissions #{unknown.join(', ')} for role #{spec['name']}" if unknown.any?
  spec["permissions"].map(&:to_sym).uniq.sort
end

def seed_roles
  CONFIG["roles"].to_h do |key, spec|
    wanted = role_permissions(spec)
    role = named(ProjectRole, spec["name"])
    if role
      held = role.permissions.uniq.sort
      held == wanted ? say("role", spec["name"], "found") : differs("role", spec["name"], "permissions (missing: #{(wanted - held).join(' ')}; extra: #{(held - wanted).join(' ')})")
    else
      role = ProjectRole.new(name: spec["name"])
      role.permissions = wanted
      role.save!
      say("role", spec["name"], "created with #{wanted.size} permissions")
    end
    [key, role]
  end
end

def transitions(key, statuses)
  rule = CONFIG["workflows"][key]
  by_name = statuses.index_by(&:name)
  if rule == "all"
    statuses.product(statuses).reject { |old, new| old == new }.map { |old, new| [old, new, false, false] }
  else
    (rule || []).map do |step|
      [by_name.fetch(step["from"]), by_name.fetch(step["to"]), step["author"] == true, step["assignee"] == true]
    end
  end
end

def seed_workflows(types, roles, statuses)
  types.each do |type|
    workflow = type.default_variant.workflow
    roles.each do |key, role|
      created = 0
      transitions(key, statuses).each do |old, new, author, assignee|
        found = Workflows::StatusTransition.find_by(workflow:, role:, old_status: old, new_status: new, author:, assignee:)
        next if found

        Workflows::StatusTransition.create!(workflow:, role:, old_status: old, new_status: new, author:, assignee:)
        created += 1
      end
      say("workflow", "#{type.name}/#{role.name}", created.zero? ? "found" : "#{created} transitions created")
    end
  end
end

def seed_custom_fields(types)
  CONFIG["custom_fields"].each_value do |spec|
    field = WorkPackageCustomField.where("LOWER(name) = ?", spec["name"].downcase).first
    if field
      wrong = []
      wrong << "format #{field.field_format}" unless field.field_format == spec["format"]
      wrong << "not for all projects" unless field.is_for_all?
      wrong << "not searchable" unless field.searchable? == (spec["searchable"] == true)
      wrong.empty? ? say("field", spec["name"], "found") : differs("field", spec["name"], wrong.join(", "))
    else
      field = WorkPackageCustomField.create!(name: spec["name"], field_format: spec["format"], is_for_all: true,
                                             searchable: spec["searchable"] == true, is_required: false,
                                             regexp: spec["regexp"].to_s, min_length: 0,
                                             max_length: spec["max_length"].to_i)
      say("field", spec["name"], "created")
    end
    types.each do |type|
      form = type.default_variant.form_configuration
      ids = form.custom_fields.pluck(:id)
      if ids.include?(field.id)
        say("field", "#{spec['name']} on #{type.name}", "found")
      else
        form.custom_field_ids = ids + [field.id]
        say("field", "#{spec['name']} on #{type.name}", "added to the form")
      end
    end
  end
end

ActiveRecord::Base.transaction do
  statuses = seed_statuses
  types = seed_types
  roles = seed_roles
  seed_workflows(types, roles, statuses) if $differences.empty?
  seed_custom_fields(types) if $differences.empty?
  raise ActiveRecord::Rollback if DRY_RUN || $differences.any?
end

if $differences.any?
  puts "refused: #{$differences.size} difference(s); nothing was written:"
  $differences.each { |line| puts "  #{line}" }
  exit 1
end
puts DRY_RUN ? "dry run: rolled back; run again without SEED_DRY_RUN=1 to write" : "seed: done"
