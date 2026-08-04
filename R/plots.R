#!/usr/bin/env Rscript
# =============================================================================
# Static, publication-quality figures for the NISAR overpass x tide model.
#
# Reads the CSVs written by the Python core; performs NO analysis of its own.
# This separation is deliberate: there is exactly one implementation of the
# constraint logic (Python), so an R figure can never silently disagree with the
# dashboard. R is used for what it is best at here -- typographically clean,
# reviewer-ready static graphics for the manuscript and the fellowship report.
#
#   Rscript R/plots.R                 # real outputs
#   Rscript R/plots.R --demo          # SYNTHETIC outputs
# =============================================================================

suppressPackageStartupMessages({
  library(readr)
  library(dplyr)
  library(ggplot2)
  library(lubridate)
  library(scales)
})

args    <- commandArgs(trailingOnly = TRUE)
demo    <- "--demo" %in% args
prefix  <- if (demo) "SYNTHETIC_" else ""
out_dir <- "outputs"
fig_dir <- file.path(out_dir, "figures")
dir.create(fig_dir, showWarnings = FALSE, recursive = TRUE)

tbl_path <- file.path(out_dir, paste0(prefix, "overpass_tide_table.csv"))
ser_path <- file.path(out_dir, paste0(prefix, "tide_series.csv"))
if (!file.exists(tbl_path)) {
  stop("Missing ", tbl_path, ". Run `python -m nisar_tide run` first.", call. = FALSE)
}

TZ <- "America/New_York"

tab <- read_csv(tbl_path, show_col_types = FALSE) %>%
  mutate(
    overpass_local = with_tz(overpass_utc, TZ),
    direction      = factor(direction, levels = c("ASCENDING", "DESCENDING")),
    status         = factor(
      ifelse(joint_constraint_met, "Feasible flight", "No feasible flight"),
      levels = c("Feasible flight", "No feasible flight")
    )
  )

ser <- read_csv(ser_path, show_col_types = FALSE) %>%
  mutate(t_local = with_tz(time_utc, TZ))

# A restrained theme: no chartjunk, legible at column width in print.
theme_rcr <- function(base_size = 11) {
  theme_minimal(base_size = base_size) +
    theme(
      panel.grid.minor   = element_blank(),
      panel.grid.major.x = element_line(linewidth = 0.2, colour = "grey90"),
      panel.grid.major.y = element_line(linewidth = 0.2, colour = "grey90"),
      plot.title         = element_text(face = "bold", size = base_size + 1),
      plot.subtitle      = element_text(colour = "grey35", size = base_size - 1),
      plot.caption       = element_text(colour = "grey45", size = base_size - 2,
                                        hjust = 0),
      legend.position    = "bottom",
      legend.title       = element_blank()
    )
}

cap <- paste0(
  "Overpasses propagated by exact 12-day repeat from archive anchors; tides are ",
  "NOAA CO-OPS astronomical predictions\n(station 8656483, Mean Lower Low Water) 
  and exclude wind ", "setup and surge.",
  if (demo) "  *** SYNTHETIC DEMONSTRATION DATA - NOT REAL ***" else ""
)

pal <- c("Feasible flight" = "#1a9850", "No feasible flight" = "#d73027")

# --- Fig 1: tide curve with overpasses ---------------------------------------
p1 <- ggplot() +
  geom_line(data = ser, aes(t_local, water_level_m),
            colour = "#3b7ea1", linewidth = 0.25, alpha = 0.85) +
  geom_point(data = tab,
             aes(overpass_local, water_level_m_mllw,
                 colour = status, shape = direction),
             size = 2.4, stroke = 0.7) +
  scale_colour_manual(values = pal, drop = FALSE) +
  scale_shape_manual(values = c(ASCENDING = 24, DESCENDING = 25), drop = FALSE) +
  scale_x_datetime(labels = date_format("%b %d", tz = TZ),
                   date_breaks = "3 weeks") +
  labs(
    title    = "NISAR overpasses on the predicted tide, Rachel Carson Reserve",
    subtitle = "Each marker is one acquisition, placed at the water level the satellite actually saw",
    x = NULL, y = "Water level (m, MLLW)", caption = cap
  ) +
  theme_rcr()

ggsave(file.path(fig_dir, paste0(prefix, "fig1_tide_overpasses.png")),
       p1, width = 10, height = 4.6, dpi = 320)

# --- Fig 2: distribution of overpass tidal phase ------------------------------
# The core VI.4 question in one panel: do the overpasses sample low water at all,
# or does the sun-synchronous/lunar mismatch strand them all near high water?
p2 <- ggplot(tab, aes(offset_to_low_min / 60, fill = direction)) +
  geom_histogram(binwidth = 0.5, colour = "white", linewidth = 0.25) +
  geom_vline(xintercept = 0, linetype = "dashed", colour = "grey30") +
  scale_fill_manual(values = c(ASCENDING = "#3b7ea1", DESCENDING = "#b5651d")) +
  labs(
    title    = "Do the overpasses actually sample low water?",
    subtitle = "Offset from the nearest predicted low tide; 0 = overpass coincides with low water",
    x = "Overpass offset from nearest low tide (h; negative = before the low)",
    y = "Number of overpasses", caption = cap
  ) +
  theme_rcr()

ggsave(file.path(fig_dir, paste0(prefix, "fig2_tidal_phase_histogram.png")),
       p2, width = 8, height = 4.4, dpi = 320)

# --- Fig 3: the joint constraint ----------------------------------------------
p3 <- ggplot(tab, aes(overpass_local, abs(offset_to_low_min) / 60,
                      colour = status, shape = direction)) +
  geom_segment(aes(xend = overpass_local, yend = 0), linewidth = 0.3, alpha = 0.5) +
  geom_point(size = 2.6, stroke = 0.7) +
  scale_colour_manual(values = pal, drop = FALSE) +
  scale_shape_manual(values = c(ASCENDING = 24, DESCENDING = 25), drop = FALSE) +
  scale_x_datetime(labels = date_format("%b %d", tz = TZ), date_breaks = "3 weeks") +
  labs(
    title    = "Campaign calendar: overpass quality and flight feasibility",
    subtitle = "Height = how far the overpass fell from low tide; colour = whether a legal near-low-tide flight exists within +/- 3 d",
    x = NULL, y = "|Offset from low tide| (h)", caption = cap
  ) +
  theme_rcr()

ggsave(file.path(fig_dir, paste0(prefix, "fig3_campaign_calendar.png")),
       p3, width = 10, height = 4.6, dpi = 320)

message("Figures written to ", fig_dir)
