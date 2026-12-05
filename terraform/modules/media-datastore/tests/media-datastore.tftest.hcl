# The decision alone, offline: the node's answer is passed through the test seam `observed`.
mock_provider "proxmox" {}

variables {
  node_name     = "pve-lab"
  content_types = ["import"]
  observed = [
    { id = "local", active = true, shared = false, content_types = ["iso", "vztmpl", "import"] },
    { id = "media", active = true, shared = true, content_types = ["iso", "vztmpl", "import"] },
  ]
}

run "usable_when_active_shared_and_complete" {
  command = plan
  assert {
    condition     = output.available && output.id == "media"
    error_message = "An active, shared media storage with the import content type is usable."
  }
}

run "refuses_an_inactive_storage" {
  command = plan
  variables {
    observed = [{ id = "media", active = false, shared = true, content_types = ["import"] }]
  }
  assert {
    condition     = !output.available && strcontains(output.message, "No fallback to node-local storage")
    error_message = "Not usable, with the message the caller shows."
  }
}

run "refuses_a_missing_storage_even_if_local_has_the_content" {
  command = plan
  variables {
    observed = [{ id = "local", active = true, shared = false, content_types = ["iso", "vztmpl", "import"] }]
  }
  assert {
    condition     = !output.available && strcontains(output.message, "No fallback to node-local storage")
    error_message = "Not usable, with the message the caller shows."
  }
}

run "refuses_a_storage_that_is_not_shared" {
  command = plan
  variables {
    observed = [{ id = "media", active = true, shared = false, content_types = ["import"] }]
  }
  assert {
    condition     = !output.available && strcontains(output.message, "No fallback to node-local storage")
    error_message = "Not usable, with the message the caller shows."
  }
}

run "refuses_a_missing_content_type" {
  command = plan
  variables {
    content_types = ["import", "vztmpl"]
    observed      = [{ id = "media", active = true, shared = true, content_types = ["import"] }]
  }
  assert {
    condition     = !output.available && strcontains(output.message, "No fallback to node-local storage")
    error_message = "Not usable, with the message the caller shows."
  }
}

run "refuses_an_unknown_state" {
  command = plan
  variables {
    observed = [{ id = "media" }]
  }
  assert {
    condition     = !output.available && strcontains(output.message, "No fallback to node-local storage")
    error_message = "Not usable, with the message the caller shows."
  }
}

run "rejects_a_node_local_datastore" {
  command = plan
  variables {
    datastore_id = "local"
  }
  expect_failures = [var.datastore_id]
}

# The live path (observed left null): the data source is read; a mocked provider answers with no list, which is the
# answer of a token that may see no storage. Not usable, never a fallback.
run "live_path_with_no_answer_is_not_usable" {
  command = plan
  variables {
    observed = null
  }
  assert {
    condition     = !output.available && strcontains(output.message, "Datastore.Audit on /storage/media")
    error_message = "No answer from the node: not usable, and the message names the missing privilege."
  }
}
