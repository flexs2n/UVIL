class Counter {
  var value: int
  constructor() ensures value == 0 { value := 0; }
  method Inc() modifies this ensures value == old(value) + 1 {
    value := value + 1;
    assert value == old(value) + 1;
  }
}
