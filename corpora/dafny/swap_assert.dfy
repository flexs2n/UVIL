method SwapAssert(x: int, y: int) returns (a: int, b: int)
  requires x >= y
{
  a := y;
  b := x;
  assert b >= a;
}
