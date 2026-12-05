procedure p(x: int)
  requires x >= 9
{
  assert forall i: int :: 0 <= i && i < 5 ==> i > 0;
}
