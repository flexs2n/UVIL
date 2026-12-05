method BadBound(a: int, b: int)
  requires a <= b
{
  assert a + 1 <= b;
}
