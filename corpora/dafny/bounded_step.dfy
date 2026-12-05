method BoundedStep(pos: int, step: int, limit: int) returns (nextPos: int)
  requires pos + step <= limit
{
  nextPos := pos + step;
  assert nextPos <= limit;
}
