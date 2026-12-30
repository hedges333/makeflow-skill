run_analysis <- function(df) {
  attach(df)
  enabled <- T
  total <<- sum(df$value, na.rm = F)
  return(list(enabled = enabled, total = total))
}
