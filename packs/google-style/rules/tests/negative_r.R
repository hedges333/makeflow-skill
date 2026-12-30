run_analysis <- function(df) {
  enabled <- TRUE
  total <- base::sum(df[["value"]], na.rm = FALSE)
  list(enabled = enabled, total = total)
}
