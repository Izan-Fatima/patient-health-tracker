/* Minimal progressive enhancement for Patient Health Tracker (no animations) */

document.addEventListener("DOMContentLoaded", function () {
  // Login / Register tabs
  var tabButtons = document.querySelectorAll("[data-tab-target]");
  tabButtons.forEach(function (btn) {
    btn.addEventListener("click", function () {
      var targetId = btn.getAttribute("data-tab-target");
      tabButtons.forEach(function (b) {
        b.classList.remove("active");
      });
      btn.classList.add("active");
      document.querySelectorAll("[data-tab-panel]").forEach(function (panel) {
        if (panel.getAttribute("data-tab-panel") === targetId) {
          panel.classList.remove("hidden");
        } else {
          panel.classList.add("hidden");
        }
      });
    });
  });

  // Add Result: auto-fill standard test metadata
  var presetSelect = document.getElementById("test_preset");
  var customGroup = document.getElementById("custom_test_group");
  var customInput = document.getElementById("custom_test_name");
  var unitInput = document.getElementById("unit");
  var refLowInput = document.getElementById("ref_low");
  var refHighInput = document.getElementById("ref_high");
  var dirSelect = document.getElementById("better_direction");
  var catalogEl = document.getElementById("standard-tests-json");

  if (presetSelect && catalogEl) {
    var specs = [];
    try {
      specs = JSON.parse(catalogEl.textContent || "[]");
    } catch (_e) {
      specs = [];
    }
    var byName = {};
    specs.forEach(function (item) {
      byName[item.name] = item;
    });

    function syncPresetFields() {
      var val = presetSelect.value;
      if (val === "__custom__") {
        if (customGroup) customGroup.classList.remove("hidden");
        if (customInput) customInput.required = true;
        return;
      }
      if (customGroup) customGroup.classList.add("hidden");
      if (customInput) customInput.required = false;

      var spec = byName[val];
      if (spec) {
        if (unitInput) unitInput.value = spec.unit || "";
        if (refLowInput) refLowInput.value = spec.ref_low !== null ? String(spec.ref_low) : "";
        if (refHighInput) refHighInput.value = spec.ref_high !== null ? String(spec.ref_high) : "";
        if (dirSelect) dirSelect.value = spec.better_direction || "range";
      }
    }

    presetSelect.addEventListener("change", syncPresetFields);
    syncPresetFields();
  }

  // Upload Report: add/remove editable rows
  var addRowBtn = document.getElementById("add-report-row-btn");
  var rowsBody = document.getElementById("report-rows-body");
  var rowTemplate = document.getElementById("report-row-template");

  if (addRowBtn && rowsBody && rowTemplate) {
    addRowBtn.addEventListener("click", function () {
      var clone = rowTemplate.content.cloneNode(true);
      rowsBody.appendChild(clone);
    });

    rowsBody.addEventListener("click", function (ev) {
      var target = ev.target;
      if (target && target.classList && target.classList.contains("remove-row-btn")) {
        var tr = target.closest("tr");
        if (tr && rowsBody.querySelectorAll("tr").length > 1) {
          tr.remove();
        }
      }
    });
  }

  // Water Intake & Reminders: optional browser notification + live timer check
  var waterPanel = document.getElementById("water-reminder-panel");
  var alertBtn = document.getElementById("enable-water-alerts-btn");
  var dueBanner = document.getElementById("water-due-banner");
  var statusTag = document.getElementById("water-status-tag");

  if (waterPanel) {
    var notifiedOnce = false;

    function syncAlertBtnLabel() {
      if (!alertBtn) return;
      if (typeof Notification === "undefined") {
        alertBtn.classList.add("hidden");
        return;
      }
      if (Notification.permission === "granted") {
        alertBtn.textContent = "Browser Alerts On";
      } else if (Notification.permission === "denied") {
        alertBtn.textContent = "Alerts Blocked in Browser";
        alertBtn.disabled = true;
      } else {
        alertBtn.textContent = "Enable Browser Alerts";
      }
    }

    function checkWaterDue() {
      var enabled = waterPanel.getAttribute("data-enabled") === "true";
      var goalMl = parseInt(waterPanel.getAttribute("data-goal-ml") || "2000", 10);
      var totalMl = parseInt(waterPanel.getAttribute("data-total-ml") || "0", 10);
      var nextIso = waterPanel.getAttribute("data-next-iso") || "";
      var isDue = waterPanel.getAttribute("data-due") === "true";

      if (!enabled || totalMl >= goalMl) {
        return;
      }
      if (!isDue && nextIso) {
        var nextAt = new Date(nextIso);
        if (!isNaN(nextAt.getTime()) && Date.now() >= nextAt.getTime()) {
          isDue = true;
          waterPanel.setAttribute("data-due", "true");
        }
      }
      if (isDue) {
        if (dueBanner) dueBanner.classList.remove("hidden");
        if (statusTag) {
          statusTag.textContent = "Reminder due now";
          statusTag.classList.add("due");
        }
        if (
          !notifiedOnce &&
          typeof Notification !== "undefined" &&
          Notification.permission === "granted"
        ) {
          notifiedOnce = true;
          var pName = waterPanel.getAttribute("data-patient-name") || "Patient";
          new Notification("Water Intake Reminder", {
            body: pName + ": Time to drink water (" + totalMl + " / " + goalMl + " mL today).",
          });
        }
      }
    }

    syncAlertBtnLabel();
    if (alertBtn && typeof Notification !== "undefined") {
      alertBtn.addEventListener("click", function () {
        if (Notification.permission === "default") {
          Notification.requestPermission().then(function () {
            syncAlertBtnLabel();
            checkWaterDue();
          });
        } else {
          syncAlertBtnLabel();
        }
      });
    }

    checkWaterDue();
    window.setInterval(checkWaterDue, 30000);
  }
});
