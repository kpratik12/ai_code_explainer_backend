async function load(url) {
  try {
    const response = await fetch(url);
    return await response.json();
  } catch (error) {
    console.error(error);
    throw error;
  }
}

while (queue.length) {
  queue.pop();
}

switch (mode) {
  case 'a':
    run();
    break;
}
