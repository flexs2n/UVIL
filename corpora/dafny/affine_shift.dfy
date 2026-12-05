method AffineShift(x: int, lo: int, hi: int) returns (y: int)
  requires lo <= x && x <= hi
{
  y := x + 1;
  assert lo + 1 <= y && y <= hi + 1;
}
