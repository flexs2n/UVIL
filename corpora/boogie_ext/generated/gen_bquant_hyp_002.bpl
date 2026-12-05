procedure p(x: int)
  requires forall i: int :: 0 <= i && i < 4 ==> x >= i
{
  assert x >= 3;
}
