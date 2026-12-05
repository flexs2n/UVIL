method CancelAdd(x: int, k: int) returns (y: int)
{
  y := x + k;
  assert y - k == x;
}
