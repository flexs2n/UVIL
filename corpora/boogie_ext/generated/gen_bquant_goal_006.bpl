procedure p(x: int)
  requires x >= 6
{
  assert forall i: int :: 0 <= i && i < 5 ==> x + i >= x;
}
